"""Flip a failure switch on the rate limiters and watch what happens.

python demos/ratelimit_demo.py --switch burst
python demos/ratelimit_demo.py --switch clock-skew
python demos/ratelimit_demo.py --switch outage --fail open
python demos/ratelimit_demo.py --switch outage --fail closed
python demos/ratelimit_demo.py --switch retry-storm
python demos/ratelimit_demo.py --switch edge-burst
python demos/ratelimit_demo.py --switch distributed
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from syslab.clock import ManualClock, SkewedClock
from syslab.ratelimit import FailPolicy, GuardedLimiter, SlidingWindowLimiter, TokenBucket
from syslab.ratelimit.guard import FlakyLimiter
from syslab.ratelimit_faults import FixedWindow


def burst() -> list[int]:
    """Same sustained rate (5/s), very different burst behaviour. Returns [bucket, window]."""
    allowed: list[int] = []
    for name, make in (
        ("token bucket cap=20 rate=5/s", lambda c: TokenBucket(20, 5, clock=c)),
        ("sliding window 5 per 1s", lambda c: SlidingWindowLimiter(5, 1.0, clock=c)),
    ):
        clock = ManualClock()
        lim = make(clock)
        ok = sum(lim.allow() for _ in range(30))
        print(f"{name:<32} instant burst of 30 -> {ok} allowed")
        allowed.append(ok)
    return allowed


type SkewRun = tuple[int, int, int, int]


def clock_skew() -> list[tuple[SkewRun, SkewRun]]:
    """Each limiter twice, without and with a -2h step. Returns (no step, step) per limiter.

    A run counts how many of 5 instant requests are allowed at t=0, after a +1h step, 5s later
    (just after the -2h step, in the run that has one) and 5s after that. Both limiters drain
    5 per 5s, so without the step every count is 5 and any 0 is the backward step's doing.
    """
    allowed: list[tuple[SkewRun, SkewRun]] = []
    print("allowed of 5 at: t=0 | +1h step | 5s later, just past any -2h step | 5s after that")
    for name, make in (
        ("token bucket", lambda c: TokenBucket(5, 1, clock=c)),
        ("sliding window", lambda c: SlidingWindowLimiter(5, 5.0, clock=c)),
    ):
        runs: list[SkewRun] = []
        for step_back in (False, True):
            base = ManualClock()
            clock = SkewedClock(base)
            lim = make(clock)
            start = sum(lim.allow() for _ in range(5))
            clock.skew(+3600)
            after_fwd = sum(lim.allow() for _ in range(5))
            base.advance(5)
            if step_back:
                clock.skew(-7200)
            later = sum(lim.allow() for _ in range(5))
            base.advance(5)
            after_that = sum(lim.allow() for _ in range(5))
            label = "with -2h step" if step_back else "without -2h step"
            print(f"{name:<15} {label:<17} {start} | {after_fwd} | {later} | {after_that}")
            runs.append((start, after_fwd, later, after_that))
        allowed.append((runs[0], runs[1]))
    print(
        "-2h: the bucket drops the 5s before the step and refills at its rate from its first call "
        "past it; the window rejects until the clock catches up, 2h later"
    )
    return allowed


def outage(policy: FailPolicy) -> tuple[list[bool], list[bool]]:
    flaky = FlakyLimiter(TokenBucket(3, 0, clock=ManualClock()))
    guarded = GuardedLimiter(flaky, policy)
    before = [guarded.allow() for _ in range(5)]
    flaky.down = True
    during = [guarded.allow() for _ in range(5)]
    print(f"fail {policy.value}: healthy {before}\n             outage  {during}")
    return before, during


def retry_storm() -> int:
    """Retry storm: 1000 clients rejected at t=0 all retry when the bucket refills at t=0.1."""
    clock = ManualClock()
    bucket = TokenBucket(10, 10, clock=clock)
    for _ in range(10):
        bucket.allow()
    clients = 1000
    print(
        f"t=0: bucket drained, {clients} clients told to retry after "
        f"{bucket.retry_after():.1f}s (same value for all)"
    )
    clock.advance(bucket.retry_after())
    ok = sum(bucket.allow() for _ in range(clients))
    print(
        f"t=0.1s: all {clients} retry together -> {ok} allowed, {clients - ok} rejected "
        "again and retrying in lockstep (add jitter to Retry-After)"
    )
    return ok


def edge_burst() -> list[int]:
    """5 requests per 1s window: a burst at t=0.9 and another at t=1.0. Returns [fixed, log]."""
    allowed: list[int] = []
    limiters: list[tuple[str, type[SlidingWindowLimiter]]] = [
        ("fixed window 5 per 1s", FixedWindow),
        ("sliding-window log 5 per 1s", SlidingWindowLimiter),
    ]
    for name, kind in limiters:
        clock = ManualClock()
        lim = kind(5, 1.0, clock=clock)
        clock.set(0.9)
        before = sum(lim.allow() for _ in range(10))
        clock.set(1.0)  # 0.1s later, across the fixed window's boundary
        after = sum(lim.allow() for _ in range(10))
        print(
            f"{name:<28} t=0.9s -> {before} allowed, t=1.0s -> {after} allowed: "
            f"{before + after} in 0.1s"
        )
        allowed.append(before + after)
    return allowed


def distributed(servers: int = 3) -> list[int]:
    """One instant of 30 requests, round-robin over N servers. Returns [per-server, shared]."""
    clock = ManualClock()
    local = [SlidingWindowLimiter(5, 1.0, clock=clock) for _ in range(servers)]
    shared = SlidingWindowLimiter(5, 1.0, clock=clock)
    per_server = sum(local[i % servers].allow() for i in range(30))
    one_store = sum(shared.allow() for _ in range(30))
    print(f"{servers} servers, each its own limit of 5 per 1s -> {per_server} of 30 allowed")
    print(f"{servers} servers sharing one limiter of 5 per 1s -> {one_store} of 30 allowed")
    return [per_server, one_store]


type Outcome = list[int] | list[tuple[SkewRun, SkewRun]] | tuple[list[bool], list[bool]] | int


def main(argv: Sequence[str] | None = None) -> Outcome:
    """Run one switch; return what it prints so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument(
        "--switch",
        required=True,
        choices=["burst", "clock-skew", "outage", "retry-storm", "edge-burst", "distributed"],
    )
    ap.add_argument("--fail", choices=["open", "closed"], default="open")
    a = ap.parse_args(argv)
    if a.switch == "burst":
        return burst()
    if a.switch == "clock-skew":
        return clock_skew()
    if a.switch == "outage":
        return outage(FailPolicy(a.fail))
    if a.switch == "edge-burst":
        return edge_burst()
    if a.switch == "distributed":
        return distributed()
    return retry_storm()


if __name__ == "__main__":
    main()
