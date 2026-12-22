"""Rotate across a list of proxies, and bench the ones that keep failing.

Each datacenter proxy is one IP, so moving to the next proxy in the list means
a new IP. ``ProxyPool`` hands them out round robin (or at random) and keeps a
failure count per proxy:

- ``get()`` returns the proxy for the next request
- ``failed(proxy)`` counts a failure (a block page, 403, 429, a timeout)
- ``succeeded(proxy)`` resets that proxy's count

After ``max_failures`` failures in a row a proxy is benched: it sits out for
``cooldown`` seconds, then rejoins with a clean record. If every proxy is
benched, ``get()`` raises ``NoProxyAvailable`` and says when the first one is
back, so the tracker can stop instead of sending more requests.
"""

from __future__ import annotations

import random
import threading
import time
from typing import Callable, Iterable, List, Optional

STRATEGIES = ("round_robin", "random")


class NoProxyAvailable(RuntimeError):
    """Raised when every proxy in the pool is benched."""

    def __init__(self, count: int, wait: float) -> None:
        super().__init__(f"all {count} proxies are benched; the first one is back in {wait:.0f}s")
        self.wait = wait


class ProxyPool:
    def __init__(
        self,
        proxies: Iterable[str],
        *,
        strategy: str = "round_robin",
        max_failures: int = 3,
        cooldown: float = 600,
        clock: Callable[[], float] = time.monotonic,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.proxies = list(dict.fromkeys(proxies))
        if not self.proxies:
            raise ValueError("the proxy list is empty")
        if strategy not in STRATEGIES:
            raise ValueError(f"strategy must be one of: {', '.join(STRATEGIES)}")
        if max_failures < 1:
            raise ValueError("max_failures must be at least 1")
        self.strategy = strategy
        self.max_failures = max_failures
        self.cooldown = cooldown
        self._clock = clock
        self._rng = rng or random.Random()
        self._failures = {proxy: 0 for proxy in self.proxies}
        self._benched_until: dict[str, float] = {}
        self._next = 0
        self._lock = threading.Lock()

    def _release_rested(self, now: float) -> None:
        for proxy, until in list(self._benched_until.items()):
            if now >= until:
                del self._benched_until[proxy]
                self._failures[proxy] = 0

    def get(self) -> str:
        with self._lock:
            now = self._clock()
            self._release_rested(now)
            available = [p for p in self.proxies if p not in self._benched_until]
            if not available:
                wait = min(self._benched_until.values()) - now
                raise NoProxyAvailable(len(self.proxies), wait)
            if self.strategy == "random":
                return self._rng.choice(available)
            for _ in range(len(self.proxies)):
                proxy = self.proxies[self._next]
                self._next = (self._next + 1) % len(self.proxies)
                if proxy not in self._benched_until:
                    return proxy
            raise AssertionError("unreachable")

    def failed(self, proxy: str) -> None:
        with self._lock:
            if proxy not in self._failures or proxy in self._benched_until:
                return
            self._failures[proxy] += 1
            if self._failures[proxy] >= self.max_failures:
                self._benched_until[proxy] = self._clock() + self.cooldown

    def succeeded(self, proxy: str) -> None:
        with self._lock:
            if proxy in self._failures:
                self._failures[proxy] = 0

    def benched(self) -> List[str]:
        """Proxies sitting out right now."""
        with self._lock:
            self._release_rested(self._clock())
            return [p for p in self.proxies if p in self._benched_until]

    def healthy(self) -> List[str]:
        """Proxies in rotation right now."""
        benched = set(self.benched())
        return [p for p in self.proxies if p not in benched]
