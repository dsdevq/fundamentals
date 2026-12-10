import random
import threading

import pytest

from syslab.cache import LRUCache
from syslab.cache.faults import EvictsMostRecent, ForgetsToTouch
from syslab.clock import ManualClock, SkewedClock


def test_basic_get_put_and_miss_default() -> None:
    c = LRUCache[str, int](2)
    c.put("a", 1)
    assert c.get("a") == 1
    assert c.get("zzz") is None
    assert c.get("zzz", -1) == -1


def test_evicts_least_recently_used() -> None:
    c = LRUCache[str, int](2)
    c.put("a", 1)
    c.put("b", 2)
    c.get("a")  # a is now newer than b
    c.put("c", 3)
    assert "b" not in c
    assert c.get("a") == 1 and c.get("c") == 3
    assert c.evictions == 1


def test_overwrite_refreshes_recency_and_does_not_evict() -> None:
    c = LRUCache[str, int](2)
    c.put("a", 1)
    c.put("b", 2)
    c.put("a", 10)
    assert c.evictions == 0
    c.put("c", 3)  # evicts b, not a
    assert c.get("a") == 10 and "b" not in c


def test_capacity_zero_stores_nothing() -> None:
    c = LRUCache[str, int](0)
    c.put("a", 1)
    assert len(c) == 0 and c.get("a") is None and c.evictions == 0


def test_capacity_one_keeps_only_latest() -> None:
    c = LRUCache[str, int](1)
    c.put("a", 1)
    c.put("b", 2)
    assert c.get("a") is None and c.get("b") == 2
    c.put("b", 3)
    assert c.get("b") == 3 and c.evictions == 1


def test_negative_capacity_and_bad_ttl_rejected() -> None:
    with pytest.raises(ValueError):
        LRUCache(-1)
    with pytest.raises(ValueError):
        LRUCache(1, ttl=0)
    with pytest.raises(ValueError):
        LRUCache[str, int](1).put("a", 1, ttl=-1)


def test_ttl_boundary_alive_just_before_expired_exactly_at() -> None:
    clock = ManualClock()
    c = LRUCache[str, int](2, ttl=10, clock=clock)
    c.put("a", 1)
    clock.set(9.999)
    assert c.get("a") == 1
    clock.set(10)  # t + ttl exactly: already expired
    assert c.get("a") is None
    assert c.expirations == 1 and len(c) == 0


def test_per_entry_ttl_overrides_default_and_none_means_forever() -> None:
    clock = ManualClock()
    c = LRUCache[str, int](3, ttl=10, clock=clock)
    c.put("short", 1, ttl=1)
    c.put("default", 2)
    c.put("forever", 3, ttl=None)
    clock.set(5)
    assert c.get("short") is None
    assert c.get("default") == 2
    clock.set(1_000_000)
    assert c.get("default") is None
    assert c.get("forever") == 3


def test_get_does_not_extend_ttl_but_put_does() -> None:
    clock = ManualClock()
    c = LRUCache[str, int](2, ttl=10, clock=clock)
    c.put("a", 1)
    clock.set(8)
    assert c.get("a") == 1  # reading is not renewal
    clock.set(10)
    assert c.get("a") is None
    c.put("a", 1)
    clock.set(18)
    c.put("a", 2)  # overwrite renews
    clock.set(27)
    assert c.get("a") == 2


def test_expired_entries_occupy_capacity_until_touched_or_purged() -> None:
    clock = ManualClock()
    c = LRUCache[str, int](2, ttl=1, clock=clock)
    c.put("a", 1)
    c.put("b", 2)
    clock.set(5)
    assert len(c) == 2  # lazy expiry: dead but still stored
    assert c.purge_expired() == 2
    assert len(c) == 0


def test_dead_entries_evict_a_live_one_where_a_purge_first_keeps_it() -> None:
    survivors: list[str | None] = []
    for purge in (False, True):
        clock = ManualClock()
        c = LRUCache[str, str](3, clock=clock)
        c.put("user", "alice")  # no TTL, and the least recently used
        c.put("tmp1", "x", ttl=1)
        c.put("tmp2", "y", ttl=1)
        clock.set(5)  # both tmp entries dead, still holding 2 of 3 slots
        if purge:
            c.purge_expired()
        c.put("new", "z")
        survivors.append(c.get("user"))
    assert survivors == [None, "alice"]  # lazy: the live entry was the victim


def _peak_misses_per_second(ttl_jitter: float, keys: int = 100, ttl: float = 60) -> int:
    """Write ``keys`` entries at t=0, read each once a second; the most first misses in one second.

    The jitter shortens each TTL at the call site by up to ``ttl_jitter`` of it, never lengthens it.
    """
    rand = random.Random(0).random
    clock = ManualClock()
    c = LRUCache[int, str](keys, clock=clock)
    for key in range(keys):
        c.put(key, "v", ttl=ttl * (1 - ttl_jitter * rand()))
    live, per_second = set(range(keys)), []
    for second in range(1, int(ttl) + 1):
        clock.set(second)
        gone = {key for key in live if c.get(key) is None}
        live -= gone
        per_second.append(len(gone))
    assert not live  # every entry missed by t=ttl, with or without jitter
    return max(per_second)


def test_entries_written_together_miss_together_and_ttl_jitter_spreads_the_misses() -> None:
    assert _peak_misses_per_second(ttl_jitter=0) == 100  # the cliff: all at t=60
    assert _peak_misses_per_second(ttl_jitter=0.5) <= 10  # spread over (30s, 60s]


def test_contains_respects_ttl_and_does_not_change_recency() -> None:
    clock = ManualClock()
    c = LRUCache[str, int](2, ttl=10, clock=clock)
    c.put("a", 1)
    c.put("b", 2)
    assert "a" in c  # must not refresh a
    c.put("c", 3)
    assert "a" not in c  # a was still the LRU victim
    clock.set(10)
    assert "b" not in c


def test_clock_going_backwards_extends_lifetime_documented_behaviour() -> None:
    clock = ManualClock(100)
    c = LRUCache[str, int](1, ttl=10, clock=clock)
    c.put("a", 1)  # expires at 110
    clock.set(50)  # clock stepped back 50s
    clock.set(109)
    assert c.get("a") == 1  # it has really lived 59s, with a 10s ttl
    clock.set(110)
    assert c.get("a") is None


def test_skewed_clock_forward_expires_a_live_entry_and_back_serves_a_stale_one() -> None:
    clock = ManualClock(1000)
    skewed = SkewedClock(clock)
    c = LRUCache[str, str](4, ttl=60, clock=skewed)
    c.put("session", "alice")
    skewed.skew(+3600)  # no real time passed, the entry is 1h "old"
    assert c.get("session") is None
    c.put("session", "alice")
    skewed.skew(-7200)
    clock.advance(500)  # 500s of real time on a 60s TTL
    assert c.get("session") == "alice"


def test_delete() -> None:
    c = LRUCache[str, int](2)
    c.put("a", 1)
    assert c.delete("a") is True
    assert c.delete("a") is False


# -- fault-injection variants ---------------------------------------------------------------


def _hot_key_loop_hit_rate(cache: LRUCache[int, str]) -> float:
    """Hot key 0 read after each of 49 cold writes: the loop demos/cache_demo.py runs."""
    cache.put(0, "hot")
    for cold in range(1, 50):
        cache.put(cold, "cold")
        cache.get(0)
    return cache.hits / (cache.hits + cache.misses)


def test_lru_keeps_the_hot_key_on_a_loop_bigger_than_the_cache() -> None:
    assert _hot_key_loop_hit_rate(LRUCache[int, str](3)) == 1.0


def test_evicts_most_recent_variant_collapses_the_hit_rate_on_a_hot_key_loop() -> None:
    assert _hot_key_loop_hit_rate(EvictsMostRecent[int, str](3)) < 0.1


def test_forgets_to_touch_variant_collapses_the_hit_rate_on_a_hot_key_loop() -> None:
    assert _hot_key_loop_hit_rate(ForgetsToTouch[int, str](3)) < 0.1


def test_evicts_most_recent_variant_loses_the_hot_key() -> None:
    good, bad = LRUCache[str, int](2), EvictsMostRecent[str, int](2)
    for c in (good, bad):
        c.put("old", 1)
        c.put("hot", 2)
        c.get("hot")
        c.put("new", 3)
    assert good.get("hot") == 2 and good.get("old") is None
    assert bad.get("hot") is None and bad.get("old") == 1  # the hot key was the victim


def test_forgets_to_touch_variant_is_fifo() -> None:
    c = ForgetsToTouch[str, int](2)
    c.put("a", 1)
    c.put("b", 2)
    c.get("a")  # should protect a, does not
    c.put("c", 3)
    assert c.get("a") is None


def test_one_scan_over_cold_keys_flushes_the_working_set() -> None:
    c = LRUCache[str, str](4)
    hot = ["h0", "h1", "h2"]
    for key in hot:
        c.put(key, "hot")
    assert all(c.get(key) == "hot" for key in hot)  # without the scan, the working set stays
    for cold in range(20):
        c.put(f"scan{cold}", "cold")  # one pass, each key used once
    assert all(c.get(key) is None for key in hot)  # LRU has no scan resistance


# -- get_or_load / cache stampede -----------------------------------------------------------


def _stampede(single_flight: bool, n: int = 8) -> int:
    cache = LRUCache[str, int](4)
    calls = 0
    count_lock = threading.Lock()
    release = threading.Event()
    barrier = threading.Barrier(n)

    def loader(key: str) -> int:
        nonlocal calls
        with count_lock:
            calls += 1
        release.wait(timeout=2)
        return 42

    results: list[int] = []

    def worker() -> None:
        barrier.wait()
        results.append(cache.get_or_load("k", loader, single_flight=single_flight))

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    # Let every thread reach its miss before the "slow backend" answers.
    threading.Event().wait(0.3)
    release.set()
    for t in threads:
        t.join()
    assert results == [42] * n
    return calls


def test_single_flight_collapses_concurrent_misses_to_one_load() -> None:
    assert _stampede(single_flight=True) == 1


def test_without_single_flight_every_concurrent_miss_hits_the_backend() -> None:
    assert _stampede(single_flight=False) > 1


def test_loader_error_propagates_to_waiters_and_is_not_cached() -> None:
    cache = LRUCache[str, int](2)

    def boom(key: str) -> int:
        raise RuntimeError("backend down")

    with pytest.raises(RuntimeError):
        cache.get_or_load("k", boom)
    assert cache.get_or_load("k", lambda k: 7) == 7  # next caller retries


def test_single_flight_rechecks_cache_when_leader_finished_after_our_miss() -> None:
    class StaleFirstLookup(LRUCache[str, int]):
        def __init__(self) -> None:
            super().__init__(2)
            self._stale = True

        def get(self, key: str, default: int | None = None) -> int | None:
            if self._stale:
                self._stale = False
                return default
            return super().get(key, default)

    cache = StaleFirstLookup()
    cache.put("k", 1)
    calls: list[str] = []

    def loader(key: str) -> int:
        calls.append(key)
        return 2

    assert cache.get_or_load("k", loader) == 1
    assert calls == []
