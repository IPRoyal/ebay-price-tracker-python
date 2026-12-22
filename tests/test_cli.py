"""The command line, end to end, against the local mock proxies."""

import csv
import sqlite3

from conftest import ENDED_URL, ITEM_URL, SEARCH_URL, fixture_bytes, proxy_list
from ebay_client import FetchPolicy
from track import main, read_watchlist

ITEM_PAGE = fixture_bytes("item_page.html")
CHEAPER = ITEM_PAGE.replace(b'"price":"49.99"', b'"price":"44.99"').replace(b"US $49.99", b"US $44.99")
SEARCH_PAGE = fixture_bytes("search_s_item.html")
BLOCK_PAGE = fixture_bytes("block_page_403.html")


def quiet_policy():
    return FetchPolicy(sleep=lambda s: None, uniform=lambda low, high: low, retries=2)


def run_cli(args, db, env=None):
    return main(["--db", str(db)] + args, env=env or {}, policy=quiet_policy())


def proxy_env(proxies):
    return {"IPROYAL_DATACENTER_PROXIES": ",".join(proxy_list(proxies).splitlines())}


def test_add_list_and_remove(tmp_path, capsys):
    db = tmp_path / "prices.db"
    assert run_cli(["add-item", "https://www.ebay.com/itm/123456789012?hash=x", "--label", "keyboard"], db) == 0
    assert run_cli(["add-search", "mechanical keyboard"], db) == 0
    assert run_cli(["list"], db) == 0
    out = capsys.readouterr().out
    assert "item    keyboard  |  not run yet" in out
    assert "search  https://www.ebay.com/sch/i.html?_nkw=mechanical+keyboard" in out
    assert run_cli(["remove", "1"], db) == 0
    assert run_cli(["remove", "1"], db) == 1


def test_two_runs_then_report_shows_the_price_drop(tmp_path, mock_proxies, capsys):
    db = tmp_path / "prices.db"
    run_cli(["add-item", ITEM_URL, "--label", "keyboard"], db)
    run_cli(["add-search", SEARCH_URL, "--label", "keyboards"], db)
    env = proxy_env(mock_proxies)

    mock_proxies[0].queue(200, ITEM_PAGE)
    mock_proxies[1].queue(200, SEARCH_PAGE)
    assert run_cli(["run"], db, env) == 0
    assert "Run 1: 2 pages, 4 rows stored, 0 failed." in capsys.readouterr().out

    # Each run starts a new pool, so the rotation starts at the first proxy again.
    mock_proxies[0].queue(200, CHEAPER)
    mock_proxies[1].queue(200, SEARCH_PAGE)
    assert run_cli(["run", "--report"], db, env) == 0
    out = capsys.readouterr().out
    assert "keyboard | 123456789012 Example Mechanical Keyboard, 87 Keys, Brown Switches: price USD 49.99 -> USD 44.99 (-5.00, -10.0%)" in out
    assert "Unchanged: 3." in out

    assert run_cli(["list"], db) == 0
    out = capsys.readouterr().out
    assert "USD 44.99, in_stock" in out
    assert "3 results, lowest USD 25.00" in out


def test_blocked_watch_is_stored_as_failed_and_the_run_goes_on(tmp_path, mock_proxies, capsys):
    db = tmp_path / "prices.db"
    run_cli(["add-item", ITEM_URL], db)
    run_cli(["add-item", ENDED_URL], db)
    for proxy in mock_proxies:
        proxy.queue(403, BLOCK_PAGE)
    mock_proxies[0].queue(200, fixture_bytes("item_page_ended.html"))
    assert run_cli(["run"], db, proxy_env(mock_proxies)) == 1
    captured = capsys.readouterr()
    assert "Run 1: 1 pages, 1 rows stored, 1 failed." in captured.out
    assert "Blocked: HTTP 403, eBay error page" in captured.err
    with sqlite3.connect(db) as conn:
        statuses = conn.execute("SELECT status, availability FROM observations ORDER BY id").fetchall()
    assert statuses == [("failed", None), ("ok", "ended")]


def test_gone_listing(tmp_path, mock_proxies, capsys):
    db = tmp_path / "prices.db"
    run_cli(["add-item", ITEM_URL], db)
    env = proxy_env(mock_proxies)
    mock_proxies[0].queue(200, ITEM_PAGE)
    run_cli(["run"], db, env)
    mock_proxies[0].queue(404, b"")
    assert run_cli(["run", "--report"], db, env) == 0
    assert "gone listed -> HTTP 404/410" in capsys.readouterr().out


def test_watchlist_file_adds_watches(tmp_path, mock_proxies, capsys):
    db = tmp_path / "prices.db"
    watchlist = tmp_path / "watchlist.txt"
    watchlist.write_text(f"# test\nitem {ITEM_URL}\nsearch {SEARCH_URL}\n", encoding="utf-8")
    for _ in range(2):  # the second run adds nothing new
        mock_proxies[0].queue(200, ITEM_PAGE)
        mock_proxies[1].queue(200, SEARCH_PAGE)
        assert run_cli(["run", "--watchlist", str(watchlist)], db, proxy_env(mock_proxies)) == 0
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM watches").fetchone()[0] == 2


def test_example_watchlist_reads():
    import os

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    entries = read_watchlist(os.path.join(root, "watchlist.example.txt"))
    assert {kind for kind, _ in entries} == {"item", "search"}


def test_report_csv_and_export(tmp_path, mock_proxies, capsys):
    db = tmp_path / "prices.db"
    run_cli(["add-item", ITEM_URL], db)
    env = proxy_env(mock_proxies)
    mock_proxies[0].queue(200, ITEM_PAGE)
    run_cli(["run"], db, env)
    mock_proxies[0].queue(200, CHEAPER)
    run_cli(["run"], db, env)

    assert run_cli(["report", "--csv", str(tmp_path / "changes.csv")], db) == 0
    assert run_cli(["export", str(tmp_path / "prices.csv")], db) == 0
    assert "Saved 2 rows" in capsys.readouterr().out
    with open(tmp_path / "prices.csv", encoding="utf-8", newline="") as handle:
        assert [r["price"] for r in csv.DictReader(handle)] == ["49.99", "44.99"]
    with open(tmp_path / "changes.csv", encoding="utf-8", newline="") as handle:
        assert [r["change"] for r in csv.DictReader(handle)] == ["price"]


def test_missing_proxy_list_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "prices.db"
    run_cli(["add-item", ITEM_URL], db)
    assert run_cli(["run"], db, {}) == 2
    assert "Proxy settings:" in capsys.readouterr().err


def test_run_with_nothing_to_track_exits_2(tmp_path, capsys):
    assert run_cli(["run"], tmp_path / "prices.db", {"PROXY_URL": "http://u:p@127.0.0.1:9"}) == 2


def test_wrong_credentials_stop_the_run(tmp_path, mock_proxies, capsys):
    db = tmp_path / "prices.db"
    run_cli(["add-item", ITEM_URL], db)
    run_cli(["add-item", ENDED_URL], db)
    env = {"IPROYAL_DATACENTER_PROXIES": f"127.0.0.1:{mock_proxies[0].port}"}  # no credentials: 407
    assert run_cli(["run"], db, env) == 2
    assert "answered 407" in capsys.readouterr().err
    assert len(mock_proxies[0].seen) == 0  # the mock answers 407 before recording


def test_proxy_url_works_for_any_proxy(tmp_path, mock_proxies, capsys):
    db = tmp_path / "prices.db"
    run_cli(["add-item", ITEM_URL], db)
    mock_proxies[2].queue(200, ITEM_PAGE)
    env = {"PROXY_URL": mock_proxies[2].url("any", "proxy"), "IPROYAL_DATACENTER_PROXIES": "203.0.113.10:12323"}
    assert run_cli(["run"], db, env) == 0
    assert mock_proxies[2].seen[0]["username"] == "any"


def test_bad_item_url_exits_2(tmp_path, capsys):
    assert run_cli(["add-item", "https://www.ebay.com/sch/i.html?_nkw=x"], tmp_path / "prices.db") == 2
    assert "no eBay item ID" in capsys.readouterr().err
