"""Flip a failure switch on the cache and watch what happens.

python demos/cache_demo.py --switch wrong-victim
python demos/cache_demo.py --switch no-touch
python demos/cache_demo.py --switch clock-skew
python demos/cache_demo.py --switch stampede
python demos/cache_demo.py --switch stampede --no-single-flight
python demos/cache_demo.py --switch scan
python demos/cache_demo.py --switch dead-entries
python demos/cache_demo.py --switch synchronized-expiry
python demos/cache_demo.py --switch stale-fill
"""

from __future__ import annotations

import argparse
import random
import threading
import time
from collections.abc import Sequence

from syslab.cache import LRUCache
from syslab.cache.faults import EvictsMostRecent, ForgetsToTouch
from syslab.cache_aside import BackingStore, CacheAside
from syslab.clock import ManualClock, SkewedClock


def loop_workload(cache: LRUCache[int, str]) -> float:
    """A hot key (0) read between every cold write: the textbook LRU-friendly pattern."""
    cache.put(0, "hot")
    for cold in range(1, 50):
        cache.put(cold, "cold")
        cache.get(0)
    hit_rate = cache.hits / (cache.hits + cache.misses)
    print(f"hit rate {hit_rate:.0%}, evictions {cache.evictions}")
    return hit_rate


def clock_skew() -> tuple[str | None, str | None]:
    """Returns what ``get`` gives after the +1h step, then after the -2h step."""
    clock = ManualClock(1000)
    skewed = SkewedClock(clock)
    cache = LRUCache[str, str](4, ttl=60, clock=skewed)
    cache.put("session", "alice")
    print("t=0s    session ->", cache.get("session"))
    skewed.skew(+3600)
    after_forward = cache.get("session")
    print("clock stepped +1h  ->", after_forward, "(valid session thrown away early)")
    cache.put("session", "alice")
    skewed.skew(-7200)
    clock.advance(500)
    after_back = cache.get("session")
    print(
        "clock stepped -2h, 500s real time later ->",
        after_back,
        "(60s TTL entry still served: stale data)",
    )
    return after_forward, after_back


def stampede(single_flight: bool, threads: int = 20) -> int:
    """Cache stampede: N threads miss one key together; single-flight lets one reach the backend."""
    cache = LRUCache[str, int](8)
    calls = 0
    lock = threading.Lock()

    def slow_backend(key: str) -> int:
        nonlocal calls
        with lock:
            calls += 1
        time.sleep(0.2)
        return 1

    workers = [
        threading.Thread(target=cache.get_or_load, args=("k", slow_backend, single_flight))
        for _ in range(threads)
    ]
    for t in workers:
        t.start()
    for t in workers:
        t.join()
    print(f"{threads} concurrent misses, single_flight={single_flight}: backend called {calls}x")
    return calls


def scan() -> tuple[int, int]:
    """Scan pollution: hits on a 3-key working set before and after one pass over 20 cold keys."""
    cache = LRUCache[str, str](4)
    hot = ["h0", "h1", "h2"]
    for key in hot:
        cache.put(key, "hot")
    before = sum(cache.get(key) is not None for key in hot)
    for cold in range(20):
        cache.put(f"scan{cold}", "cold")  # each read once, never again
    after = sum(cache.get(key) is not None for key in hot)
    print(f"working set of 3 in a cache of 4: {before} of 3 hits before the scan")
    print(f"after one pass over 20 cold keys:  {after} of 3 hits (LRU has no scan resistance)")
    return before, after


def dead_entries() -> tuple[str | None, str | None]:
    """A live entry, then two 1s-TTL entries, then a new key at t=5. Returns the live one's value
    with lazy expiry, then with ``purge_expired()`` run before the new key."""
    found: list[str | None] = []
    for purge in (False, True):
        clock = ManualClock()
        cache = LRUCache[str, str](3, clock=clock)
        cache.put("user", "alice")  # no TTL: live for good
        cache.put("tmp1", "x", ttl=1)
        cache.put("tmp2", "y", ttl=1)
        clock.set(5)  # tmp1 and tmp2 are dead but still hold 2 of the 3 slots
        if purge:
            cache.purge_expired()
        cache.put("new", "z")
        found.append(cache.get("user"))
        how = "purge_expired() first" if purge else "lazy expiry only"
        print(f"{how:<21}: put a 4th key -> live 'user' is {found[-1]!r}")
    return found[0], found[1]


def synchronized_expiry(keys: int = 100, ttl: float = 60) -> tuple[int, int]:
    """Entries written together, read once a second. Returns the most misses in any one second,
    without jitter, then with each TTL shortened by up to 50% at the call site."""
    peaks: list[int] = []
    for jitter in (0.0, 0.5):
        rand = random.Random(0).random
        clock = ManualClock()
        cache = LRUCache[int, str](keys, clock=clock)
        for key in range(keys):
            cache.put(key, "v", ttl=ttl * (1 - jitter * rand()))
        live = set(range(keys))
        misses: dict[int, int] = {}
        for second in range(1, int(ttl) + 1):
            clock.set(second)
            gone = {key for key in live if cache.get(key) is None}
            live -= gone
            if gone:
                misses[second] = len(gone)
        peak_second = max(misses, key=lambda s: misses[s])
        print(
            f"ttl jitter {jitter:.0%}: {sum(misses.values())} misses over {len(misses)} second(s),"
            f" peak {misses[peak_second]} at t={peak_second}s"
        )
        peaks.append(misses[peak_second])
    return peaks[0], peaks[1]


def stale_fill(ttl: float = 60) -> tuple[int | None, int | None]:
    """A reader misses and loads price 100, a write sets 120 and invalidates, then the reader
    fills. Returns what a read 59s later gets, with a plain fill, then with a versioned fill."""
    seen: list[int | None] = []
    for versioned in (False, True):
        clock = ManualClock()
        store = BackingStore[str, int]()
        store.write("price", 100)
        cache = CacheAside(store, capacity=8, ttl=ttl, clock=clock, versioned_fill=versioned)
        loaded = cache.load("price")  # the reader missed, read version 1, and stalls here
        assert loaded is not None
        cache.write("price", 120)  # store updated, cache entry deleted
        filled = cache.fill("price", *loaded)  # the reader wakes and fills what it read
        clock.advance(ttl - 1)
        seen.append(cache.read("price"))
        how = "versioned fill" if versioned else "plain fill"
        fill = "lands" if filled else "refused"
        print(
            f"{how:<14}: write 120, then the old fill of 100 {fill}"
            f" -> read {ttl - 1:.0f}s later gets {seen[-1]}"
        )
    return seen[0], seen[1]


type Outcome = (
    float | tuple[str | None, str | None] | int | tuple[int, int] | tuple[int | None, int | None]
)


def main(argv: Sequence[str] | None = None) -> Outcome:
    """Run one switch; return what it prints so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument(
        "--switch",
        required=True,
        choices=[
            "baseline",
            "wrong-victim",
            "no-touch",
            "clock-skew",
            "stampede",
            "scan",
            "dead-entries",
            "synchronized-expiry",
            "stale-fill",
        ],
    )
    ap.add_argument("--no-single-flight", action="store_true")
    a = ap.parse_args(argv)
    if a.switch == "baseline":
        return loop_workload(LRUCache(3))
    if a.switch == "wrong-victim":
        return loop_workload(EvictsMostRecent(3))
    if a.switch == "no-touch":
        return loop_workload(ForgetsToTouch(3))
    if a.switch == "clock-skew":
        return clock_skew()
    if a.switch == "scan":
        return scan()
    if a.switch == "dead-entries":
        return dead_entries()
    if a.switch == "synchronized-expiry":
        return synchronized_expiry()
    if a.switch == "stale-fill":
        return stale_fill()
    return stampede(single_flight=not a.no_single_flight)


if __name__ == "__main__":
    main()
