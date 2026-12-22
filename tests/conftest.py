import contextlib
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "examples"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mock_proxy import MockProxy  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

# Plain-HTTP targets, so requests sends them to the proxy as is instead of
# opening a CONNECT tunnel. The mock proxies answer them themselves.
ITEM_URL = "http://ebay.test/itm/123456789012"
ENDED_URL = "http://ebay.test/itm/987654321098"
SEARCH_URL = "http://ebay.test/sch/i.html?_nkw=mechanical+keyboard"


def fixture_bytes(name: str) -> bytes:
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


def fixture_text(name: str) -> str:
    return fixture_bytes(name).decode("utf-8")


@pytest.fixture
def mock_proxies():
    """Three local mock proxies: each one stands in for one datacenter IP."""
    with contextlib.ExitStack() as stack:
        yield [stack.enter_context(MockProxy()) for _ in range(3)]


def proxy_list(proxies, username="user123", password="pass321"):
    """The proxies as a dashboard-style list: host:port:user:pass, one per line."""
    return "\n".join(f"127.0.0.1:{p.port}:{username}:{password}" for p in proxies)


class RecordingSleep:
    """Records the delays it is asked for instead of waiting."""

    def __init__(self) -> None:
        self.calls = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def no_sleep():
    return RecordingSleep()
