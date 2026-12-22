"""SQLite storage: what to watch, each run, and every price seen.

Three tables:

- ``watches``: item pages and searches to track
- ``runs``: one row per ``track.py run``
- ``observations``: one row per item per run (a search adds one row per
  result), or one row with ``status = 'failed'`` when a page couldn't be
  fetched

``changes()`` compares a run with the last earlier run in which each watch
was fetched, and lists price, shipping and availability changes, plus items
that appeared in or dropped out of a search. ``export_csv()`` writes every
observation to CSV.
"""

from __future__ import annotations

import csv
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable, List, Optional

from ebay_parser import ITEM_FIELDS

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('item', 'search')),
    target TEXT NOT NULL,
    label TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    added_at TEXT NOT NULL,
    UNIQUE (kind, target)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    pages INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    watch_id INTEGER NOT NULL REFERENCES watches(id),
    observed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'failed', 'not_found')),
    error TEXT,
    proxy TEXT,
    item_id TEXT,
    url TEXT,
    title TEXT,
    price REAL,
    price_max REAL,
    currency TEXT,
    price_text TEXT,
    condition TEXT,
    shipping_cost REAL,
    shipping_currency TEXT,
    shipping_text TEXT,
    availability TEXT,
    availability_text TEXT,
    seller TEXT,
    source TEXT
);
CREATE INDEX IF NOT EXISTS observations_by_watch ON observations (watch_id, run_id, item_id);
"""

OBSERVATION_FIELDS = ["status", "error", "proxy"] + ITEM_FIELDS
EXPORT_FIELDS = ["run_id", "observed_at", "watch_id", "watch_kind", "watch"] + OBSERVATION_FIELDS
CHANGE_FIELDS = ["run_id", "watch_id", "watch", "item_id", "title", "change", "old", "new", "delta", "percent", "url"]

# Fields whose change goes in the report, with the label it gets.
TRACKED = (("price", "price"), ("price_max", "price (high end)"), ("currency", "currency"),
           ("shipping_cost", "shipping"), ("availability", "availability"))


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: str) -> sqlite3.Connection:
    """Open (and create if needed) the database at ``path``."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


# --- Watches -------------------------------------------------------------------


def add_watch(conn: sqlite3.Connection, kind: str, target: str, label: Optional[str] = None,
              now: Callable[[], str] = utc_now) -> int:
    """Add an item or search to track and return its ID. Adding it again re-activates it."""
    row = conn.execute("SELECT id FROM watches WHERE kind = ? AND target = ?", (kind, target)).fetchone()
    if row:
        conn.execute("UPDATE watches SET active = 1, label = COALESCE(?, label) WHERE id = ?", (label, row["id"]))
        conn.commit()
        return row["id"]
    cursor = conn.execute(
        "INSERT INTO watches (kind, target, label, added_at) VALUES (?, ?, ?, ?)", (kind, target, label, now())
    )
    conn.commit()
    return cursor.lastrowid


def remove_watch(conn: sqlite3.Connection, watch_id: int) -> bool:
    """Stop tracking a watch. Its history stays in the database."""
    cursor = conn.execute("UPDATE watches SET active = 0 WHERE id = ? AND active = 1", (watch_id,))
    conn.commit()
    return cursor.rowcount > 0


def watches(conn: sqlite3.Connection, active_only: bool = True) -> List[sqlite3.Row]:
    query = "SELECT * FROM watches" + (" WHERE active = 1" if active_only else "") + " ORDER BY id"
    return conn.execute(query).fetchall()


def watch_name(row) -> str:
    """How a watch is shown in reports: its label, or the item URL or search URL."""
    return row["label"] or row["target"]


def latest_observations(conn: sqlite3.Connection, watch_id: int) -> List[sqlite3.Row]:
    """The rows from the last run that fetched this watch."""
    run = conn.execute(
        "SELECT MAX(run_id) AS run_id FROM observations WHERE watch_id = ? AND status != 'failed'", (watch_id,)
    ).fetchone()["run_id"]
    if run is None:
        return []
    return conn.execute(
        "SELECT * FROM observations WHERE watch_id = ? AND run_id = ? ORDER BY id", (watch_id, run)
    ).fetchall()


# --- Runs ----------------------------------------------------------------------


def start_run(conn: sqlite3.Connection, now: Callable[[], str] = utc_now) -> int:
    cursor = conn.execute("INSERT INTO runs (started_at) VALUES (?)", (now(),))
    conn.commit()
    return cursor.lastrowid


def finish_run(conn: sqlite3.Connection, run_id: int, pages: int, failed: int,
               now: Callable[[], str] = utc_now) -> None:
    conn.execute("UPDATE runs SET finished_at = ?, pages = ?, failed = ? WHERE id = ?", (now(), pages, failed, run_id))
    conn.commit()


def add_observations(conn: sqlite3.Connection, run_id: int, watch_id: int, rows: Iterable[dict],
                     status: str = "ok", error: Optional[str] = None, proxy: Optional[str] = None,
                     now: Callable[[], str] = utc_now) -> int:
    """Store one row per item. Returns how many rows were stored."""
    columns = ["run_id", "watch_id", "observed_at"] + OBSERVATION_FIELDS
    sql = f"INSERT INTO observations ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})"
    stamp = now()
    count = 0
    for row in rows:
        values = dict(row, status=status, error=error, proxy=proxy)
        conn.execute(sql, [run_id, watch_id, stamp] + [values.get(name) for name in OBSERVATION_FIELDS])
        count += 1
    conn.commit()
    return count


def last_run_id(conn: sqlite3.Connection) -> Optional[int]:
    row = conn.execute("SELECT MAX(id) AS id FROM runs WHERE finished_at IS NOT NULL").fetchone()
    return row["id"]


# --- Changes since the last run ------------------------------------------------------


@dataclass
class Change:
    run_id: int
    watch_id: int
    watch: str
    item_id: Optional[str]
    title: Optional[str]
    change: str  # price, shipping, availability, ..., new, gone, failed
    old: object = None
    new: object = None
    url: Optional[str] = None

    @property
    def delta(self) -> Optional[float]:
        if isinstance(self.old, (int, float)) and isinstance(self.new, (int, float)):
            return round(self.new - self.old, 2)
        return None

    @property
    def percent(self) -> Optional[float]:
        if self.delta is not None and self.old:
            return round(self.delta / self.old * 100, 1)
        return None

    def as_row(self) -> dict:
        return {
            "run_id": self.run_id, "watch_id": self.watch_id, "watch": self.watch, "item_id": self.item_id,
            "title": self.title, "change": self.change, "old": self.old, "new": self.new,
            "delta": self.delta, "percent": self.percent, "url": self.url,
        }


@dataclass
class Report:
    run_id: Optional[int]
    started_at: Optional[str] = None
    changes: List[Change] = field(default_factory=list)
    unchanged: int = 0
    first_seen: int = 0  # watches fetched for the first time in this run


def _rows(conn, watch_id: int, run_id: int, statuses=("ok",)) -> List[sqlite3.Row]:
    marks = ", ".join("?" for _ in statuses)
    return conn.execute(
        f"SELECT * FROM observations WHERE watch_id = ? AND run_id = ? AND status IN ({marks}) ORDER BY id",
        (watch_id, run_id, *statuses),
    ).fetchall()


def changes(conn: sqlite3.Connection, run_id: Optional[int] = None) -> Report:
    """What changed in run ``run_id`` (default: the last finished run) since each watch's previous run."""
    run_id = run_id or last_run_id(conn)
    if run_id is None:
        return Report(None)
    run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise ValueError(f"no run with ID {run_id}")
    report = Report(run_id, run["started_at"])

    for watch in conn.execute(
        "SELECT DISTINCT w.* FROM watches w JOIN observations o ON o.watch_id = w.id WHERE o.run_id = ? ORDER BY w.id",
        (run_id,),
    ):
        name = watch_name(watch)
        for row in _rows(conn, watch["id"], run_id, ("failed",)):
            report.changes.append(Change(run_id, watch["id"], name, row["item_id"], row["title"], "failed",
                                         new=row["error"], url=row["url"] or watch["target"]))

        previous_run = conn.execute(
            "SELECT MAX(run_id) AS id FROM observations WHERE watch_id = ? AND run_id < ? AND status != 'failed'",
            (watch["id"], run_id),
        ).fetchone()["id"]
        current = {r["item_id"]: r for r in _rows(conn, watch["id"], run_id, ("ok", "not_found"))}
        if previous_run is None:
            if current:
                report.first_seen += 1
            continue
        before = {r["item_id"]: r for r in _rows(conn, watch["id"], previous_run, ("ok", "not_found"))}

        for item_id, now_row in current.items():
            old_row = before.get(item_id)
            if now_row["status"] == "not_found":
                if old_row is not None and old_row["status"] == "ok":
                    report.changes.append(Change(run_id, watch["id"], name, item_id, old_row["title"], "gone",
                                                 old="listed", new="HTTP 404/410", url=now_row["url"]))
                continue
            if old_row is None or old_row["status"] != "ok":
                report.changes.append(Change(run_id, watch["id"], name, item_id, now_row["title"], "new",
                                             new=now_row["price"], url=now_row["url"]))
                continue
            changed = False
            for column, label in TRACKED:
                if old_row[column] != now_row[column]:
                    report.changes.append(Change(run_id, watch["id"], name, item_id, now_row["title"], label,
                                                 old=old_row[column], new=now_row[column], url=now_row["url"]))
                    changed = True
            if not changed:
                report.unchanged += 1

        if watch["kind"] == "search" and current:
            for item_id, old_row in before.items():
                if item_id not in current and old_row["status"] == "ok":
                    report.changes.append(Change(run_id, watch["id"], name, item_id, old_row["title"], "gone",
                                                 old=old_row["price"], new="not in results", url=old_row["url"]))
    return report


def _money(value, currency) -> str:
    if value is None:
        return "none"
    return f"{currency + ' ' if currency else ''}{value:,.2f}"


def format_report(report: Report, conn: Optional[sqlite3.Connection] = None) -> str:
    """The report as plain text, one line per change."""
    if report.run_id is None:
        return "No finished runs yet. Add a watch and run: python track.py run"
    lines = [f"Run {report.run_id} ({report.started_at}) compared with each watch's previous run"]
    currency_of = {}
    if conn is not None:
        for row in conn.execute("SELECT item_id, currency FROM observations WHERE run_id = ?", (report.run_id,)):
            currency_of[row["item_id"]] = row["currency"]
    for change in report.changes:
        title = (change.title or "")[:60]
        head = f"- {change.watch} | {change.item_id or '-'} {title}".rstrip()
        currency = currency_of.get(change.item_id)
        if change.change in ("price", "price (high end)", "shipping"):
            delta = change.delta
            arrow = f"{_money(change.old, currency)} -> {_money(change.new, currency)}"
            if delta is not None:
                pct = f", {change.percent:+.1f}%" if change.percent is not None else ""
                arrow += f" ({delta:+,.2f}{pct})"
            lines.append(f"{head}: {change.change} {arrow}")
        elif change.change == "new":
            lines.append(f"{head}: new, {_money(change.new, currency)}")
        elif change.change == "failed":
            lines.append(f"{head}: fetch failed ({change.new})")
        else:
            lines.append(f"{head}: {change.change} {change.old} -> {change.new}")
    if not report.changes:
        lines.append("No changes.")
    lines.append(f"Unchanged: {report.unchanged}. Watches fetched for the first time: {report.first_seen}.")
    return "\n".join(lines)


# --- CSV -------------------------------------------------------------------------


def _write_csv(rows: Iterable[dict], path: str, fields: List[str]) -> int:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    count = 0
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "" if row.get(key) is None else row.get(key) for key in fields})
            count += 1
    return count


def export_csv(conn: sqlite3.Connection, path: str, watch_id: Optional[int] = None) -> int:
    """Write every observation (or one watch's) to CSV, oldest first. Returns the row count."""
    query = (
        "SELECT o.*, w.kind AS watch_kind, COALESCE(w.label, w.target) AS watch "
        "FROM observations o JOIN watches w ON w.id = o.watch_id"
    )
    params: tuple = ()
    if watch_id is not None:
        query += " WHERE o.watch_id = ?"
        params = (watch_id,)
    query += " ORDER BY o.run_id, o.watch_id, o.id"
    return _write_csv((dict(row) for row in conn.execute(query, params)), path, EXPORT_FIELDS)


def export_changes_csv(report: Report, path: str) -> int:
    return _write_csv((change.as_row() for change in report.changes), path, CHANGE_FIELDS)
