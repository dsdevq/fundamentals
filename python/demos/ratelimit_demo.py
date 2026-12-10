"""Flip a failure switch on the rate limiters and watch what happens.

python demos/ratelimit_demo.py --switch burst
python demos/ratelimit_demo.py --switch clock-skew
python demos/ratelimit_demo.py --switch outage --fail open
python demos/ratelimit_demo.py --switch outage --fail closed
python demos/ratelimit_demo.py --switch retry-storm
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from syslab.clock import ManualClock, SkewedClock
from syslab.ratelimit import FailPolicy, GuardedLimiter, SlidingWindowLimiter, TokenBucket
from syslab.ratelimit.guard import FlakyLimiter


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


def clock_skew() -> list[tuple[int, int, int]]:
    """Returns (drained, after +1h, after -2h) for the bucket, then for the window."""
    allowed: list[tuple[int, int, int]] = []
    for name, make in (
        ("token bucket", lambda c: TokenBucket(5, 1, clock=c)),
        ("sliding window", lambda c: SlidingWindowLimiter(5, 5.0, clock=c)),
    ):
        base = ManualClock()
        clock = SkewedClock(base)
        lim = make(clock)
        used = sum(lim.allow() for _ in range(5))
        clock.skew(+3600)
        after_fwd = sum(lim.allow() for _ in range(5))
        clock.skew(-7200)
        after_back = sum(lim.allow() for _ in range(5))
        print(
            f"{name:<15} drained {used}; +1h jump -> {after_fwd} allowed; "
            f"then -2h jump -> {after_back} allowed"
        )
        allowed.append((used, after_fwd, after_back))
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


type Outcome = list[int] | list[tuple[int, int, int]] | tuple[list[bool], list[bool]] | int


def main(argv: Sequence[str] | None = None) -> Outcome:
    """Run one switch; return what it prints so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument(
        "--switch", required=True, choices=["burst", "clock-skew", "outage", "retry-storm"]
    )
    ap.add_argument("--fail", choices=["open", "closed"], default="open")
    a = ap.parse_args(argv)
    if a.switch == "burst":
        return burst()
    if a.switch == "clock-skew":
        return clock_skew()
    if a.switch == "outage":
        return outage(FailPolicy(a.fail))
    return retry_storm()


if __name__ == "__main__":
    main()
