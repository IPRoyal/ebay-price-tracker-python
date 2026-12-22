"""The example scripts and the live check load, and the alert example finds drops."""

import importlib.util
import os
import py_compile

import pytest

import store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = ["examples/track_one_item.py", "examples/check_proxy_list.py", "examples/price_drop_alert.py",
           "scripts/live_check.py"]


@pytest.mark.parametrize("path", SCRIPTS)
def test_script_compiles(path):
    py_compile.compile(os.path.join(ROOT, path), doraise=True)


def load(path):
    spec = importlib.util.spec_from_file_location(os.path.basename(path)[:-3], os.path.join(ROOT, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_price_drop_alert_finds_drops_over_the_threshold(tmp_path):
    alert = load("examples/price_drop_alert.py")
    conn = store.connect(str(tmp_path / "prices.db"))
    watch = store.add_watch(conn, "search", "https://www.ebay.com/sch/i.html?_nkw=x")
    for prices in ((100.0, 50.0), (90.0, 49.0)):  # -10% and -2%
        run = store.start_run(conn)
        rows = [{"item_id": str(100000000001 + n), "price": p, "currency": "USD"} for n, p in enumerate(prices)]
        store.add_observations(conn, run, watch, rows)
        store.finish_run(conn, run, 1, 0)
    assert [c.item_id for c in alert.drops(conn, 5)] == ["100000000001"]
    assert len(alert.drops(conn, 1)) == 2


def test_live_check_needs_a_proxy_list(tmp_path, monkeypatch):
    live = load("scripts/live_check.py")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("IPROYAL_DATACENTER_PROXIES", raising=False)
    monkeypatch.setattr(live, "load_dotenv_if_present", lambda: None)
    with pytest.raises(ValueError, match="proxies.txt"):
        live.main()
