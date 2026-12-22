"""Fetch eBay pages through a rotating list of proxies.

- A random pause before every request after the first one (3 to 8 seconds
  by default).
- Each request takes the next proxy from the pool, so consecutive requests go
  out from different datacenter IPs.
- On HTTP 403 or 429, a block or challenge page, a 5xx, a timeout or a
  connection error: the pool counts a failure for that proxy, the client
  waits (exponential backoff, or Retry-After if it's longer), and retries on
  the next proxy. A proxy that fails three times in a row is benched.
- HTTP 404 or 410: the listing is gone. No retry.
- HTTP 407: the proxy rejected the username and password. No retry, since a
  new IP won't fix that.

Every wait goes through ``policy.sleep``, so tests can record the delays
instead of waiting.
"""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Callable, Mapping, Optional

import requests

from ebay_parser import block_reason
from proxy_config import proxy_label
from proxy_pool import ProxyPool

logger = logging.getLogger(__name__)

# Names the tool honestly. Change it with EbayClient(headers=...).
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; ebay-price-tracker-python; +https://github.com/IPRoyal/ebay-price-tracker-python)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
}
BLOCK_STATUSES = frozenset({403, 429})
SERVER_ERRORS = frozenset({500, 502, 503, 504})
GONE_STATUSES = frozenset({404, 410})


class Blocked(Exception):
    """eBay or the network refused the request, and every retry failed too."""

    def __init__(self, reason: str, status: Optional[int] = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


class NotFound(Exception):
    """eBay answered 404 or 410: the listing doesn't exist (any more)."""


class ProxyAuthFailed(RuntimeError):
    """The proxy answered 407: check the username and password, or the whitelisted IP."""


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    html: str
    proxy: str  # host:port of the proxy that got the page
    attempts: int


@dataclass
class FetchPolicy:
    """How long to wait between requests and how to retry.

    Retries wait ``backoff_base * 2 ** (n - 1)`` seconds plus up to ``jitter``
    seconds, capped at ``max_backoff``. A Retry-After header that asks for
    longer wins.
    """

    min_delay: float = 3.0
    max_delay: float = 8.0
    retries: int = 3
    backoff_base: float = 10.0
    max_backoff: float = 120.0
    jitter: float = 3.0
    timeout: float = 30.0
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)
    uniform: Callable[[float, float], float] = field(default=random.uniform, repr=False)

    def __post_init__(self) -> None:
        if self.min_delay < 0 or self.max_delay < self.min_delay:
            raise ValueError("need 0 <= min_delay <= max_delay")
        if self.retries < 0:
            raise ValueError("retries can't be negative")

    def delay(self) -> float:
        """The random pause between two requests."""
        return self.uniform(self.min_delay, self.max_delay)

    def backoff(self, retry_number: int) -> float:
        """The wait before retry 1, 2, 3, ..."""
        base = min(self.backoff_base * 2 ** (retry_number - 1), self.max_backoff)
        return base + self.uniform(0, self.jitter)


class _Retryable(Exception):
    def __init__(self, reason: str, status: Optional[int] = None, retry_after: Optional[float] = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.retry_after = retry_after


def retry_after_seconds(headers: Mapping[str, str]) -> Optional[float]:
    """The Retry-After header in seconds, if it's a number. HTTP dates are ignored."""
    value = headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        return None


class EbayClient:
    def __init__(
        self,
        pool: ProxyPool,
        policy: Optional[FetchPolicy] = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.pool = pool
        self.policy = policy or FetchPolicy()
        self.headers = dict(headers or DEFAULT_HEADERS)
        self._started = False

    def _pause(self) -> None:
        if self._started:
            self.policy.sleep(self.policy.delay())
        self._started = True

    def _get_once(self, url: str, proxy: str) -> requests.Response:
        # A fresh session per request: no cookies carried from one IP to the next.
        with requests.Session() as session:
            session.headers.update(self.headers)
            try:
                response = session.get(
                    url, proxies={"http": proxy, "https": proxy}, timeout=self.policy.timeout
                )
            except requests.exceptions.ProxyError as exc:
                # For HTTPS targets a 407 arrives as a failed CONNECT tunnel.
                if "407" in str(exc):
                    raise ProxyAuthFailed(
                        f"{proxy_label(proxy)} answered 407: check the username and password"
                    ) from exc
                raise _Retryable(type(exc).__name__) from exc
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
                raise _Retryable(type(exc).__name__) from exc

        status = response.status_code
        if status == 407:
            raise ProxyAuthFailed(f"{proxy_label(proxy)} answered 407: check the username and password")
        if status in GONE_STATUSES:
            raise NotFound(f"HTTP {status} for {url}")
        reason = block_reason(response.text, response.url)
        if status in BLOCK_STATUSES or status in SERVER_ERRORS:
            detail = f"HTTP {status}" + (f", {reason}" if reason else "")
            raise _Retryable(detail, status, retry_after_seconds(response.headers))
        if reason:
            raise _Retryable(reason, status)
        response.raise_for_status()
        return response

    def fetch(self, url: str) -> Page:
        """GET ``url``; on a block or network failure, back off and retry on the next proxy."""
        self._pause()  # a retry waits for its backoff instead
        for attempt in range(1, self.policy.retries + 2):
            proxy = self.pool.get()  # raises NoProxyAvailable if every proxy is benched
            try:
                response = self._get_once(url, proxy)
            except NotFound:
                self.pool.succeeded(proxy)  # the proxy worked; the listing is gone
                raise
            except _Retryable as exc:
                self.pool.failed(proxy)
                if attempt > self.policy.retries:
                    raise Blocked(exc.reason, exc.status) from exc
                wait = self.policy.backoff(attempt)
                if exc.retry_after is not None:
                    wait = max(wait, min(exc.retry_after, self.policy.max_backoff))
                logger.warning(
                    "%s via %s on %s. Retry %d in %.1fs on the next proxy.",
                    exc.reason, proxy_label(proxy), url, attempt, wait,
                )
                self.policy.sleep(wait)
                continue
            self.pool.succeeded(proxy)
            return Page(url, response.url, response.status_code, response.text, proxy_label(proxy), attempt)
        raise AssertionError("unreachable")
