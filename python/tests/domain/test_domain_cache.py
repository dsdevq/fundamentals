"""Owner-blessed cases 1-9: LRU/TTL cache with cache-aside (fundamentals#7, exercise 5).

Each docstring is the blessed line, and the expected values are typed from it.
Agents do not edit this folder.
"""

import threading
from collections.abc import Callable

import pytest

from syslab.cache import LRUCache
from syslab.cache_aside import BackingStore, CacheAside
from syslab.clock import ManualClock


def test_case_01_a_read_saves_a_key_from_eviction() -> None:
    """Why does a read save a key from eviction? Capacity 2: put a, put b, read a, put c
    → b is evicted, a and c stay. [LRU vs LFU vs FIFO]"""
    cache = LRUCache[str, int](2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")
    cache.put("c", 3)

    assert "b" not in cache
    assert "a" in cache
    assert "c" in cache


def test_case_02_a_forward_clock_step_expires_a_live_session() -> None:
    """What does a forward clock step do to a session cache? TTL 60s: put at t=1000, one second
    later the clock reads 4600 → miss, although the session had 59s left. [Clock stepped forward]"""
    clock = ManualClock(1000)
    cache = LRUCache[str, str](4, ttl=60, clock=clock)
    cache.put("session", "alice")

    clock.set(4600)

    assert cache.get("session") is None


def test_case_03_a_backward_clock_step_serves_a_value_past_its_ttl() -> None:
    """And a backward step? TTL 60s: put at t=1000, clock steps back to 0, then 500s pass
    → the value is still served, long past its TTL. [Clock stepped back]"""
    clock = ManualClock(1000)
    cache = LRUCache[str, str](4, ttl=60, clock=clock)
    cache.put("session", "alice")

    clock.set(0)
    clock.advance(500)

    assert cache.get("session") == "alice"


@pytest.mark.parametrize(
    ("purge_first", "live_stays"), [(False, False), (True, True)], ids=["lazy", "purged"]
)
def test_case_04_an_expired_entry_evicts_a_live_one(purge_first: bool, live_stays: bool) -> None:
    """How can an expired entry evict a live one? Capacity 2: put live (no TTL), put dead
    (TTL 10s), at t=20 put new → live is evicted. Same steps with purge_expired() before the last
    put → live stays. [Dead entries hold capacity]"""
    clock = ManualClock()
    cache = LRUCache[str, str](2, clock=clock)
    cache.put("live", "x", ttl=None)
    cache.put("dead", "x", ttl=10)

    clock.set(20)
    if purge_first:
        cache.purge_expired()
    cache.put("new", "x")

    assert ("live" in cache) is live_stays


def test_case_05_a_failed_load_is_not_cached() -> None:
    """Is a failed load cached? The loader raises on its first call and returns "v" on its second:
    first get_or_load → the error, second → "v", 2 loader calls in total. [Loader error]"""
    cache = LRUCache[str, str](2)
    error = ConnectionError("backend down")
    calls = 0

    def loader(key: str) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise error
        return "v"

    with pytest.raises(ConnectionError) as raised:
        cache.get_or_load("k", loader)
    assert raised.value is error
    assert cache.get_or_load("k", loader) == "v"
    assert calls == 2


def test_case_06_twenty_concurrent_misses_make_one_backend_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hot key expires under load: how many backend calls? 20 threads miss one key together
    → 1 loader call, and all 20 get its value. [Cache stampede]"""
    cache = LRUCache[str, str](2)
    all_missed = threading.Barrier(20, timeout=10)
    real_get: Callable[[str, str | None], str | None] = cache.get

    def get_then_wait_for_the_others(key: str, default: str | None = None) -> str | None:
        found = real_get(key, default)
        all_missed.wait()
        return found

    monkeypatch.setattr(cache, "get", get_then_wait_for_the_others)
    calls: list[str] = []
    values: list[str] = []

    def loader(key: str) -> str:
        calls.append(key)
        return "v"

    threads = [
        threading.Thread(target=lambda: values.append(cache.get_or_load("hot", loader)))
        for _ in range(20)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(calls) == 1
    assert values == ["v"] * 20


def test_case_07_a_stale_fill_is_refused() -> None:
    """Walk me through the stale fill. Store has price 100: a reader misses and loads 100, a writer
    sets 120, then the reader fills 100 → the fill is refused and the next read returns 120.
    [Stale fill]"""
    store = BackingStore[str, int]()
    store.write("price", 100)
    aside = CacheAside(store, capacity=4)

    assert aside.lookup("price") is None
    loaded = aside.load("price")
    assert loaded is not None
    value, version = loaded
    assert value == 100

    aside.write("price", 120)

    assert aside.fill("price", value, version) is False
    assert aside.read("price") == 120


def test_case_08_the_ttl_bounds_a_lost_invalidation() -> None:
    """What bounds the damage if the invalidation is lost? TTL 60s: 100 is cached at t=0, the store
    changes to 120 and the delete never happens → a read at t=59 gets 100, a read at t=60 gets 120.
    [Failed invalidation]"""
    clock = ManualClock()
    store = BackingStore[str, int]()
    store.write("price", 100)
    aside = CacheAside(store, capacity=4, ttl=60, clock=clock)
    assert aside.read("price") == 100

    store.write("price", 120)

    clock.set(59)
    assert aside.read("price") == 100
    clock.set(60)
    assert aside.read("price") == 120


def test_case_09_one_scan_flushes_the_hot_keys() -> None:
    """Why can one nightly report ruin the hit rate? Capacity 3 holding hot keys a, b, c: put s1,
    s2, s3 once each → none of a, b, c is left. [Scan pollution]"""
    cache = LRUCache[str, str](3)
    for key in ("a", "b", "c"):
        cache.put(key, "hot")

    for key in ("s1", "s2", "s3"):
        cache.put(key, "cold")

    assert [key for key in ("a", "b", "c") if key in cache] == []
