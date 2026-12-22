"""Rotation, pauses, backoff and retries, through three local mock proxies."""

import socket

import pytest

from conftest import ITEM_URL, fixture_bytes, proxy_list
from ebay_client import DEFAULT_HEADERS, Blocked, EbayClient, FetchPolicy, NotFound, ProxyAuthFailed
from proxy_config import parse_proxy_list
from proxy_pool import NoProxyAvailable, ProxyPool

ITEM_PAGE = fixture_bytes("item_page.html")
BLOCK_PAGE = fixture_bytes("block_page_403.html")
CHALLENGE = fixture_bytes("challenge_page.html")


def policy(sleep, **kwargs):
    # uniform() returns the lower bound, so delays are predictable.
    return FetchPolicy(sleep=sleep, uniform=lambda low, high: low, **kwargs)


def client_for(proxies, sleep, **kwargs):
    pool = ProxyPool(parse_proxy_list(proxy_list(proxies)), **kwargs.pop("pool", {}))
    return EbayClient(pool, policy(sleep, **kwargs))


def test_each_request_goes_out_through_the_next_proxy(mock_proxies, no_sleep):
    client = client_for(mock_proxies, no_sleep)
    pages = [client.fetch(f"{ITEM_URL}?n={n}") for n in range(4)]
    assert [len(p.seen) for p in mock_proxies] == [2, 1, 1]
    assert [page.proxy for page in pages] == [f"127.0.0.1:{mock_proxies[i].port}" for i in (0, 1, 2, 0)]
    assert no_sleep.calls == [3.0, 3.0, 3.0]  # a pause before every request but the first


def test_credentials_and_user_agent_reach_the_proxy(mock_proxies, no_sleep):
    client_for(mock_proxies, no_sleep).fetch(ITEM_URL)
    record = mock_proxies[0].seen[0]
    assert (record["username"], record["password"]) == ("user123", "pass321")
    assert record["user_agent"] == DEFAULT_HEADERS["User-Agent"]
    assert "ebay-price-tracker-python" in record["user_agent"]


def test_403_block_page_backs_off_and_retries_on_the_next_ip(mock_proxies, no_sleep):
    mock_proxies[0].queue(403, BLOCK_PAGE)
    mock_proxies[1].queue(200, ITEM_PAGE)
    page = client_for(mock_proxies, no_sleep).fetch(ITEM_URL)
    assert page.proxy.endswith(str(mock_proxies[1].port))
    assert page.attempts == 2
    assert no_sleep.calls == [10.0]  # the first backoff, no extra pause


def test_429_waits_for_retry_after(mock_proxies, no_sleep):
    mock_proxies[0].queue(429, b"", headers={"Retry-After": "60"})
    mock_proxies[1].queue(200, ITEM_PAGE)
    client_for(mock_proxies, no_sleep).fetch(ITEM_URL)
    assert no_sleep.calls == [60.0]


def test_retry_after_is_capped_at_max_backoff(mock_proxies, no_sleep):
    mock_proxies[0].queue(429, b"", headers={"Retry-After": "3600"})
    client_for(mock_proxies, no_sleep).fetch(ITEM_URL)
    assert no_sleep.calls == [120.0]


def test_challenge_page_with_200_is_retried_and_never_answered(mock_proxies, no_sleep):
    mock_proxies[0].queue(200, CHALLENGE)
    page = client_for(mock_proxies, no_sleep).fetch(ITEM_URL)
    assert page.attempts == 2
    assert len(mock_proxies[0].seen) == 1  # one request to the challenge, nothing sent back to it


def test_redirect_to_splashui_is_retried(mock_proxies, no_sleep):
    mock_proxies[0].queue(302, b"", headers={"Location": "http://ebay.test/splashui/challenge?ap=1"})
    mock_proxies[0].queue(200, b"<html><body>check</body></html>")
    page = client_for(mock_proxies, no_sleep).fetch(ITEM_URL)
    assert page.attempts == 2
    assert page.final_url == ITEM_URL


def test_backoff_doubles_and_gives_up_after_the_last_retry(mock_proxies, no_sleep):
    for proxy in mock_proxies:
        proxy.queue(403, BLOCK_PAGE)
        proxy.queue(403, BLOCK_PAGE)
    with pytest.raises(Blocked) as error:
        client_for(mock_proxies, no_sleep, retries=3).fetch(ITEM_URL)
    assert error.value.status == 403
    assert "eBay error page" in error.value.reason
    assert no_sleep.calls == [10.0, 20.0, 40.0]
    assert sum(len(p.seen) for p in mock_proxies) == 4


def test_404_is_not_retried(mock_proxies, no_sleep):
    mock_proxies[0].queue(404, b"<html>gone</html>")
    with pytest.raises(NotFound):
        client_for(mock_proxies, no_sleep).fetch(ITEM_URL)
    assert sum(len(p.seen) for p in mock_proxies) == 1


def test_407_stops_at_once(mock_proxies, no_sleep):
    pool = ProxyPool(parse_proxy_list(f"127.0.0.1:{mock_proxies[0].port}"))  # no credentials
    with pytest.raises(ProxyAuthFailed):
        EbayClient(pool, policy(no_sleep)).fetch(ITEM_URL)
    assert no_sleep.calls == []


def _dead_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_connection_error_moves_to_the_next_ip(mock_proxies, no_sleep):
    entries = f"127.0.0.1:{_dead_port()}:user123:pass321\n" + proxy_list(mock_proxies[:1])
    client = EbayClient(ProxyPool(parse_proxy_list(entries)), policy(no_sleep, timeout=5))
    page = client.fetch(ITEM_URL)
    assert page.attempts == 2
    assert len(mock_proxies[0].seen) == 1


def test_a_proxy_that_keeps_failing_is_benched(mock_proxies, no_sleep):
    for _ in range(3):
        mock_proxies[0].queue(403, BLOCK_PAGE)
    client = client_for(mock_proxies[:2], no_sleep, retries=1)
    for _ in range(3):
        client.fetch(ITEM_URL)  # proxy 0 fails, proxy 1 gets the page
        client.pool._next = 0  # start each fetch at proxy 0 again
    assert client.pool.benched() == [client.pool.proxies[0]]
    client.fetch(ITEM_URL)
    assert len(mock_proxies[0].seen) == 3  # benched: no fourth request


def test_all_proxies_benched_raises(mock_proxies, no_sleep):
    mock_proxies[0].queue(403, BLOCK_PAGE)
    client = client_for(mock_proxies[:1], no_sleep, retries=2, pool={"max_failures": 1})
    with pytest.raises(NoProxyAvailable):
        client.fetch(ITEM_URL)
