"""SQLite history, the change report and CSV export."""

import csv

import pytest

import store


@pytest.fixture
def conn(tmp_path):
    connection = store.connect(str(tmp_path / "prices.db"))
    yield connection
    connection.close()


def item(item_id, price, **extra):
    row = {"item_id": item_id, "url": f"https://www.ebay.com/itm/{item_id}", "title": f"Item {item_id}",
           "price": price, "currency": "USD", "shipping_cost": 0.0, "availability": "in_stock"}
    row.update(extra)
    return row


def record_run(conn, results):
    """results: {watch_id: [rows]} or {watch_id: 'failed'}"""
    run_id = store.start_run(conn)
    for watch_id, rows in results.items():
        if rows == "failed":
            store.add_observations(conn, run_id, watch_id, [{"item_id": None}], status="failed", error="Blocked: HTTP 403")
        elif rows == "not_found":
            store.add_observations(conn, run_id, watch_id, [{"item_id": "100000000001"}], status="not_found")
        else:
            store.add_observations(conn, run_id, watch_id, rows, proxy="203.0.113.10:12323")
    store.finish_run(conn, run_id, len(results), 0)
    return run_id


def test_add_watch_is_idempotent_and_remove_keeps_history(conn):
    first = store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001")
    assert store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001") == first
    record_run(conn, {first: [item("100000000001", 10.0)]})
    assert store.remove_watch(conn, first)
    assert store.watches(conn) == []
    assert len(store.latest_observations(conn, first)) == 1
    assert store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001", "again") == first
    assert store.watches(conn)[0]["label"] == "again"


def test_first_run_has_no_changes(conn):
    watch = store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001")
    record_run(conn, {watch: [item("100000000001", 10.0)]})
    report = store.changes(conn)
    assert report.changes == []
    assert report.first_seen == 1


def test_price_drop_shipping_and_availability_changes(conn):
    watch = store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001", "keyboard")
    record_run(conn, {watch: [item("100000000001", 50.0)]})
    record_run(conn, {watch: [item("100000000001", 45.0, shipping_cost=5.99, availability="out_of_stock")]})
    report = store.changes(conn)
    found = {c.change: c for c in report.changes}
    assert set(found) == {"price", "shipping", "availability"}
    assert (found["price"].old, found["price"].new, found["price"].delta, found["price"].percent) == (50.0, 45.0, -5.0, -10.0)
    assert (found["shipping"].old, found["shipping"].new) == (0.0, 5.99)
    assert found["availability"].new == "out_of_stock"
    text = store.format_report(report, conn)
    assert "keyboard | 100000000001 Item 100000000001: price USD 50.00 -> USD 45.00 (-5.00, -10.0%)" in text


def test_unchanged_items_are_counted(conn):
    watch = store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001")
    record_run(conn, {watch: [item("100000000001", 10.0)]})
    record_run(conn, {watch: [item("100000000001", 10.0)]})
    report = store.changes(conn)
    assert (report.changes, report.unchanged) == ([], 1)
    assert "No changes." in store.format_report(report)


def test_search_reports_new_and_gone_items(conn):
    watch = store.add_watch(conn, "search", "https://www.ebay.com/sch/i.html?_nkw=x", "x")
    record_run(conn, {watch: [item("100000000001", 10.0), item("100000000002", 20.0)]})
    record_run(conn, {watch: [item("100000000002", 19.0), item("100000000003", 30.0)]})
    kinds = sorted((c.change, c.item_id) for c in store.changes(conn).changes)
    assert kinds == [("gone", "100000000001"), ("new", "100000000003"), ("price", "100000000002")]


def test_a_failed_run_is_skipped_when_comparing(conn):
    watch = store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001")
    record_run(conn, {watch: [item("100000000001", 10.0)]})
    record_run(conn, {watch: "failed"})
    failed = store.changes(conn)
    assert [c.change for c in failed.changes] == ["failed"]
    assert "fetch failed (Blocked: HTTP 403)" in store.format_report(failed)
    record_run(conn, {watch: [item("100000000001", 12.0)]})
    change = store.changes(conn).changes[0]
    assert (change.change, change.old, change.new) == ("price", 10.0, 12.0)  # compared with run 1


def test_a_listing_that_disappears_is_reported_gone(conn):
    watch = store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001")
    record_run(conn, {watch: [item("100000000001", 10.0)]})
    record_run(conn, {watch: "not_found"})
    assert [c.change for c in store.changes(conn).changes] == ["gone"]


def test_report_on_an_earlier_run(conn):
    watch = store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001")
    record_run(conn, {watch: [item("100000000001", 10.0)]})
    second = record_run(conn, {watch: [item("100000000001", 8.0)]})
    record_run(conn, {watch: [item("100000000001", 8.0)]})
    assert store.changes(conn).changes == []
    assert [c.new for c in store.changes(conn, second).changes] == [8.0]
    with pytest.raises(ValueError):
        store.changes(conn, 99)


def test_no_runs_yet(conn):
    report = store.changes(conn)
    assert report.run_id is None
    assert "No finished runs yet" in store.format_report(report)


def test_export_csv_and_changes_csv(conn, tmp_path):
    watch = store.add_watch(conn, "item", "https://www.ebay.com/itm/100000000001", "keyboard")
    record_run(conn, {watch: [item("100000000001", 10.0)]})
    record_run(conn, {watch: [item("100000000001", 9.5)]})
    path = tmp_path / "out" / "prices.csv"
    assert store.export_csv(conn, str(path)) == 2
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [r["price"] for r in rows] == ["10.0", "9.5"]
    assert rows[0]["watch"] == "keyboard" and rows[0]["proxy"] == "203.0.113.10:12323"
    assert list(rows[0])[:5] == ["run_id", "observed_at", "watch_id", "watch_kind", "watch"]

    changes_path = tmp_path / "changes.csv"
    assert store.export_changes_csv(store.changes(conn), str(changes_path)) == 1
    with open(changes_path, encoding="utf-8", newline="") as handle:
        change = next(csv.DictReader(handle))
    assert (change["change"], change["old"], change["new"], change["delta"], change["percent"]) == (
        "price", "10.0", "9.5", "-0.5", "-5.0")
