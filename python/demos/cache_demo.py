"""Flip a failure switch on the cache and watch what happens.

python demos/cache_demo.py --switch wrong-victim
python demos/cache_demo.py --switch no-touch
python demos/cache_demo.py --switch clock-skew
python demos/cache_demo.py --switch stampede
python demos/cache_demo.py --switch stampede --no-single-flight
"""

from __future__ import annotations

import argparse
import threading
import time
from collections.abc import Sequence

from syslab.cache import LRUCache
from syslab.cache.faults import EvictsMostRecent, ForgetsToTouch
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


type Outcome = float | tuple[str | None, str | None] | int


def main(argv: Sequence[str] | None = None) -> Outcome:
    """Run one switch; return what it prints so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument(
        "--switch",
        required=True,
        choices=["baseline", "wrong-victim", "no-touch", "clock-skew", "stampede"],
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
    return stampede(single_flight=not a.no_single_flight)


if __name__ == "__main__":
    main()
