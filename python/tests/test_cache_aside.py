from syslab.cache_aside import BackingStore, CacheAside
from syslab.clock import ManualClock


def test_store_write_bumps_the_version_from_one() -> None:
    store = BackingStore[str, int]()
    assert store.read("k") is None
    assert store.write("k", 10) == 1
    assert store.write("k", 11) == 2
    assert store.read("k") == (11, 2)


def test_read_misses_once_then_serves_from_the_cache() -> None:
    store = BackingStore[str, int]()
    store.write("price", 100)
    ca = CacheAside(store, capacity=8)
    assert ca.read("price") == 100
    assert ca.read("price") == 100
    assert store.reads == 1 and ca.cache.hits == 1


def test_read_of_a_key_the_store_lacks_returns_none_and_caches_nothing() -> None:
    ca = CacheAside(BackingStore[str, int](), capacity=8)
    assert ca.read("ghost") is None
    assert "ghost" not in ca.cache


def test_write_invalidates_so_the_next_read_loads_the_new_value() -> None:
    store = BackingStore[str, int]()
    store.write("price", 100)
    ca = CacheAside(store, capacity=8)
    assert ca.read("price") == 100
    ca.write("price", 120)
    assert "price" not in ca.cache
    assert ca.read("price") == 120
    assert store.reads == 2


def test_stale_fill_serves_the_old_value_after_a_write_unless_the_fill_is_versioned() -> None:
    """The stale fill, driven step by step: no threads, no sleeps.

    The reader misses and loads price 100 (version 1), then stalls. A write sets 120 and deletes
    the cache entry. The reader wakes and fills 100. A plain fill lands and is served until the
    60s TTL runs out; a versioned fill is refused because version 2 was already seen.
    """
    seen = {}
    for versioned in (False, True):
        clock = ManualClock()
        store = BackingStore[str, int]()
        store.write("price", 100)
        ca = CacheAside(store, capacity=8, ttl=60, clock=clock, versioned_fill=versioned)

        assert ca.lookup("price") is None  # reader: miss
        loaded = ca.load("price")  # reader: reads version 1, then stalls
        assert loaded == (100, 1)
        assert ca.write("price", 120) == 2  # writer: store first, then invalidate
        filled = ca.fill("price", *loaded)  # reader: fills after the invalidation

        clock.advance(59)
        seen[versioned] = (filled, ca.read("price"))
        clock.advance(1)  # the stale entry's TTL runs out
        assert ca.read("price") == 120

    assert seen[False] == (True, 100), "plain fill: the old value is served after the write"
    assert seen[True] == (False, 120), "versioned fill: the old fill is refused"


def test_versioned_fill_still_fills_a_value_loaded_after_the_write() -> None:
    store = BackingStore[str, int]()
    store.write("price", 100)
    ca = CacheAside(store, capacity=8)
    ca.write("price", 120)
    assert ca.fill("price", 120, 2)
    assert ca.lookup("price") == 120 and ca.refused_fills == 0
