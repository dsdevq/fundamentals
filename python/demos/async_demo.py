"""Flip a failure switch on async Python and watch what happens.

Each switch runs the failing side, then the fixed side, one line each.

python demos/async_demo.py --switch blocked-loop
python demos/async_demo.py --switch lost-await
python demos/async_demo.py --switch no-backpressure
python demos/async_demo.py --switch timeout-leak
python demos/async_demo.py --switch swallowed-cancel
python benchmarks/bench_gil.py        # the sixth: CPU-bound work, threads against processes
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence

from syslab.async_pitfalls import blocked_loop, flood, lost_await, swallowed_cancel, timeout_leak

CALLS = 1000
CAPACITY = 50


def blocked() -> tuple[int, int]:
    """Returns the heartbeats that ran during the read (on the loop, in to_thread)."""
    on_loop, offloaded = blocked_loop(False), blocked_loop(True)
    print(f"{'blocking read on the loop':<28} -> {on_loop} heartbeats ran during the read")
    print(f"{'read in asyncio.to_thread':<28} -> {offloaded} heartbeats ran during the read")
    return on_loop, offloaded


def lost() -> tuple[int, int]:
    """Returns the items stored (call without await, with await)."""
    stored_bad, warned = lost_await(False)
    stored_ok, _ = lost_await(True)
    print(f"{'save(...) without await':<28} -> {stored_bad} item stored; Python said: {warned}")
    print(f"{'await save(...)':<28} -> {stored_ok} item stored")
    return stored_bad, stored_ok


def no_backpressure() -> tuple[int, int]:
    """Returns the calls the backend refused (plain gather, gather behind a semaphore)."""

    def run(name: str, bounded: bool) -> int:
        b = flood(CALLS, CAPACITY, bounded)
        print(
            f"{name:<28} -> {b.served} served, {b.rejected} refused, "
            f"at most {b.peak} at once (capacity {CAPACITY})"
        )
        return b.rejected

    return run(f"gather {CALLS}, no semaphore", False), run(
        f"gather {CALLS}, Semaphore({CAPACITY})", True
    )


def timeout_leak_demo() -> tuple[int, int]:
    """Returns the steps the job took after the caller gave up (asyncio.wait, asyncio.wait_for)."""
    leaked, cancelled = timeout_leak(False), timeout_leak(True)
    print(f"{'asyncio.wait(timeout=)':<28} -> job took {leaked} more steps after the caller left")
    print(f"{'asyncio.wait_for':<28} -> job took {cancelled} more steps after the caller left")
    return leaked, cancelled


def swallowed() -> tuple[int, int]:
    """Returns the tasks still alive after shutdown (cancel swallowed, cancel re-raised)."""
    bad, _ = swallowed_cancel(True)
    ok, _ = swallowed_cancel(False)
    print(f"{'except CancelledError: pass':<28} -> {bad} of 3 tasks still alive after shutdown")
    print(f"{'except ...: raise':<28} -> {ok} of 3 tasks still alive after shutdown")
    return bad, ok


SWITCHES: dict[str, Callable[[], tuple[int, int]]] = {
    "blocked-loop": blocked,
    "lost-await": lost,
    "no-backpressure": no_backpressure,
    "timeout-leak": timeout_leak_demo,
    "swallowed-cancel": swallowed,
}


def main(argv: Sequence[str] | None = None) -> tuple[int, int]:
    """Run one switch; return (failing side, fixed side) so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--switch", required=True, choices=list(SWITCHES))
    a = ap.parse_args(argv)
    return SWITCHES[a.switch]()


if __name__ == "__main__":
    main()
