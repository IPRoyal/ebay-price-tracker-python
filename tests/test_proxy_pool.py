"""Rotation across the list and the failure bench."""

import random

import pytest

from proxy_pool import NoProxyAvailable, ProxyPool

A, B, C = "http://u:p@203.0.113.10:12323", "http://u:p@203.0.113.11:12323", "http://u:p@203.0.113.12:12323"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_round_robin_cycles_through_the_list():
    pool = ProxyPool([A, B, C])
    assert [pool.get() for _ in range(6)] == [A, B, C, A, B, C]


def test_random_picks_from_the_list_and_is_repeatable_with_a_seed():
    first = [ProxyPool([A, B, C], strategy="random", rng=random.Random(7)).get() for _ in range(1)]
    pool = ProxyPool([A, B, C], strategy="random", rng=random.Random(7))
    picks = [pool.get() for _ in range(30)]
    assert set(picks) == {A, B, C}
    assert picks[0] == first[0]


def test_three_failures_in_a_row_bench_a_proxy():
    clock = Clock()
    pool = ProxyPool([A, B, C], max_failures=3, cooldown=600, clock=clock)
    for _ in range(3):
        pool.failed(B)
    assert pool.benched() == [B]
    assert [pool.get() for _ in range(4)] == [A, C, A, C]


def test_a_success_resets_the_count():
    pool = ProxyPool([A, B], max_failures=3)
    pool.failed(A)
    pool.failed(A)
    pool.succeeded(A)
    pool.failed(A)
    assert pool.benched() == []


def test_a_benched_proxy_comes_back_after_the_cooldown():
    clock = Clock()
    pool = ProxyPool([A, B], max_failures=1, cooldown=600, clock=clock)
    pool.failed(A)
    assert pool.healthy() == [B]
    clock.now += 600
    assert pool.healthy() == [A, B]


def test_all_benched_raises_with_the_wait():
    clock = Clock()
    pool = ProxyPool([A, B], max_failures=1, cooldown=600, clock=clock)
    pool.failed(A)
    clock.now += 100
    pool.failed(B)
    with pytest.raises(NoProxyAvailable) as error:
        pool.get()
    assert error.value.wait == pytest.approx(500)


def test_random_strategy_skips_benched_proxies():
    pool = ProxyPool([A, B, C], strategy="random", max_failures=1, rng=random.Random(1))
    pool.failed(A)
    assert A not in {pool.get() for _ in range(30)}


@pytest.mark.parametrize("kwargs", [{"strategy": "fastest"}, {"max_failures": 0}])
def test_bad_settings_raise(kwargs):
    with pytest.raises(ValueError):
        ProxyPool([A], **kwargs)


def test_empty_list_raises():
    with pytest.raises(ValueError):
        ProxyPool([])
