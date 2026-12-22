"""Track eBay prices: add items and searches, run on a schedule, report changes.

    python track.py add-item https://www.ebay.com/itm/123456789012
    python track.py add-search "mechanical keyboard" --label keyboards
    python track.py run
    python track.py report
    python track.py export output/prices.csv

Proxy settings come from .env (see .env.example): IPROYAL_DATACENTER_PROXIES
or proxies.txt, or PROXY_URL for any other proxy. The database is
data/prices.db unless --db or PRICE_DB says otherwise.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Mapping, Optional, Sequence

import store
from ebay_client import EbayClient, FetchPolicy
from ebay_parser import item_url, search_url
from proxy_config import ProxyConfigError, load_dotenv_if_present, proxies_from_env
from proxy_pool import STRATEGIES, ProxyPool
from tracker import run_watches

DEFAULT_DB = os.path.join("data", "prices.db")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Track eBay item and search prices through a proxy list.")
    parser.add_argument("--db", help=f"SQLite file (default: PRICE_DB or {DEFAULT_DB})")
    parser.add_argument("-v", "--verbose", action="store_true", help="Log each page and retry")
    commands = parser.add_subparsers(dest="command", required=True)

    add_item = commands.add_parser("add-item", help="Track one or more item pages")
    add_item.add_argument("items", nargs="+", help="Item URLs (.../itm/123456789012) or item numbers")
    add_item.add_argument("--label", help="A name for the report (one item only)")
    add_item.add_argument("--site", default="www.ebay.com", help="eBay site for bare item numbers")

    add_search = commands.add_parser("add-search", help="Track the results of a search")
    add_search.add_argument("query", help="Keywords, or a search URL copied from your browser")
    add_search.add_argument("--label", help="A name for the report")
    add_search.add_argument("--site", default="www.ebay.com", help="eBay site for keyword searches")

    commands.add_parser("list", help="Show what's tracked and the last price seen")

    remove = commands.add_parser("remove", help="Stop tracking a watch (its history stays)")
    remove.add_argument("watch_id", type=int)

    run = commands.add_parser("run", help="Fetch every watch once and store the prices")
    run.add_argument("--watchlist", help="Add the items and searches in this file before running")
    run.add_argument("--limit", type=int, default=20, help="Results kept per search (default 20)")
    run.add_argument("--strategy", choices=STRATEGIES, default=None,
                     help="Proxy order: round_robin (default) or random")
    run.add_argument("--retries", type=int, default=3, help="Retries per page, each on the next proxy (default 3)")
    run.add_argument("--min-delay", type=float, default=3.0, help="Shortest pause between requests, seconds")
    run.add_argument("--max-delay", type=float, default=8.0, help="Longest pause between requests, seconds")
    run.add_argument("--report", action="store_true", help="Print the change report after the run")

    report = commands.add_parser("report", help="Price changes since each watch's previous run")
    report.add_argument("--run", type=int, help="Report on this run (default: the last one)")
    report.add_argument("--csv", help="Also write the changes to this CSV file")

    export = commands.add_parser("export", help="Write every stored observation to CSV")
    export.add_argument("path", help="CSV file to write, e.g. output/prices.csv")
    export.add_argument("--watch", type=int, help="Only this watch")
    return parser


def read_watchlist(path: str, site: str = "www.ebay.com") -> list:
    """Read ``item <url or number>`` and ``search <keywords or URL>`` lines. # starts a comment."""
    entries = []
    with open(path, encoding="utf-8") as handle:
        for number, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            kind, _, target = line.partition(" ")
            target = target.strip()
            if kind == "item" and target:
                entries.append(("item", item_url(target, site)))
            elif kind == "search" and target:
                entries.append(("search", search_url(target, site)))
            else:
                raise ValueError(f"{path}, line {number}: start the line with 'item' or 'search'")
    return entries


def _pool_from_env(env: Mapping[str, str], strategy: Optional[str]) -> ProxyPool:
    proxies = proxies_from_env(env)
    strategy = strategy or env.get("IPROYAL_DATACENTER_ROTATION", "").strip() or "round_robin"
    if strategy not in STRATEGIES:
        raise ProxyConfigError(f"IPROYAL_DATACENTER_ROTATION must be one of: {', '.join(STRATEGIES)}")
    return ProxyPool(proxies, strategy=strategy)


def _money(value, currency) -> str:
    return "-" if value is None else f"{currency or ''} {value:,.2f}".strip()


def cmd_list(conn) -> int:
    rows = store.watches(conn)
    if not rows:
        print("Nothing tracked yet. Add an item: python track.py add-item <URL>")
        return 0
    for watch in rows:
        seen = store.latest_observations(conn, watch["id"])
        ok = [r for r in seen if r["status"] == "ok"]
        if watch["kind"] == "item" and ok:
            last = f"{_money(ok[0]['price'], ok[0]['currency'])}, {ok[0]['availability'] or '?'} ({ok[0]['observed_at']})"
        elif ok:
            prices = [r["price"] for r in ok if r["price"] is not None]
            low = f", lowest {_money(min(prices), ok[0]['currency'])}" if prices else ""
            last = f"{len(ok)} results{low} ({ok[0]['observed_at']})"
        elif seen:
            last = f"{seen[0]['status']} ({seen[0]['observed_at']})"
        else:
            last = "not run yet"
        print(f"{watch['id']:>3}  {watch['kind']:<6}  {store.watch_name(watch)}  |  {last}")
    return 0


def main(argv: Optional[Sequence[str]] = None, env: Optional[Mapping[str, str]] = None,
         policy: Optional[FetchPolicy] = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")
    if env is None:
        load_dotenv_if_present()
        env = os.environ
    conn = store.connect(args.db or env.get("PRICE_DB", "").strip() or DEFAULT_DB)

    try:
        if args.command == "add-item":
            if args.label and len(args.items) > 1:
                print("--label works with one item at a time.", file=sys.stderr)
                return 2
            for item in args.items:
                watch_id = store.add_watch(conn, "item", item_url(item, args.site), args.label)
                print(f"Watch {watch_id}: item {item_url(item, args.site)}")
            return 0
        if args.command == "add-search":
            target = search_url(args.query, args.site)
            print(f"Watch {store.add_watch(conn, 'search', target, args.label)}: search {target}")
            return 0
        if args.command == "list":
            return cmd_list(conn)
        if args.command == "remove":
            if store.remove_watch(conn, args.watch_id):
                print(f"Stopped tracking watch {args.watch_id}. Its history stays in the database.")
                return 0
            print(f"No active watch {args.watch_id}.", file=sys.stderr)
            return 1
        if args.command == "report":
            report = store.changes(conn, args.run)
            print(store.format_report(report, conn))
            if args.csv:
                count = store.export_changes_csv(report, args.csv)
                print(f"Saved {count} changes to {args.csv}")
            return 0
        if args.command == "export":
            count = store.export_csv(conn, args.path, args.watch)
            print(f"Saved {count} rows to {args.path}")
            return 0

        # run
        if args.watchlist:
            for kind, target in read_watchlist(args.watchlist):
                store.add_watch(conn, kind, target)
        if not store.watches(conn):
            print("Nothing to track. Add an item or search first, or pass --watchlist.", file=sys.stderr)
            return 2
        pool = _pool_from_env(env, args.strategy)
        policy = policy or FetchPolicy(retries=args.retries, min_delay=args.min_delay, max_delay=args.max_delay)
        result = run_watches(conn, EbayClient(pool, policy), search_limit=args.limit)
        print(f"Run {result.run_id}: {result.pages} pages, {result.items} rows stored, {result.failed} failed.")
        for error in result.errors:
            print(f"  failed: {error}", file=sys.stderr)
        if result.stopped:
            print(result.stopped, file=sys.stderr)
        if args.report:
            print(store.format_report(store.changes(conn, result.run_id), conn))
        if result.auth_failed:
            return 2
        return 1 if result.failed else 0
    except ProxyConfigError as exc:
        print(f"Proxy settings: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
