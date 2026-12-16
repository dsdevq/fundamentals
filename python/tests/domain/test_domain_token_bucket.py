"""Owner-blessed cases 10-17: token bucket (fundamentals#7, exercise 5).

Each docstring is the blessed line, and the expected values are typed from it.
Agents do not edit this folder.
"""

import math

import pytest

from syslab.clock import ManualClock
from syslab.ratelimit import FailPolicy, GuardedLimiter, TokenBucket
from syslab.ratelimit.guard import FlakyLimiter


def allowed(bucket: TokenBucket, requests: int) -> int:
    return sum(bucket.allow() for _ in range(requests))


def test_case_10_a_burst_of_capacity_then_the_refill_rate() -> None:
    """How big a burst is allowed, and what rate after it? Capacity 10, 2 tokens/s: 12 requests at
    t=0 → 10 allowed; 3 requests at t=1 → 2 allowed. [Burst: up to capacity]"""
    clock = ManualClock()
    bucket = TokenBucket(10, 2, clock=clock)

    assert allowed(bucket, 12) == 10
    clock.set(1)
    assert allowed(bucket, 3) == 2


def test_case_11_a_forward_clock_step_gives_one_fresh_burst() -> None:
    """What does a forward clock step give away? Capacity 10, 2 tokens/s, drained: clock steps +1h
    → 10 of the next 15 requests are allowed, a whole fresh burst and no more.
    [Clock forward jump]"""
    clock = ManualClock()
    bucket = TokenBucket(10, 2, clock=clock)
    assert bucket.allow(cost=10)

    clock.advance(3600)

    assert allowed(bucket, 15) == 10


def test_case_12_a_backward_clock_step_loses_time_but_does_not_freeze() -> None:
    """What does a backward clock step cost? Capacity 5, 1 token/s, drained at t=100: clock steps to
    40 → 0 allowed; at t=43 → 3 allowed, without waiting to reach 100 again.
    [Clock backward jump]"""
    clock = ManualClock(100)
    bucket = TokenBucket(5, 1, clock=clock)
    assert bucket.allow(cost=5)

    clock.set(40)
    assert allowed(bucket, 5) == 0
    clock.set(43)
    assert allowed(bucket, 5) == 3


def test_case_13_retry_after_is_the_time_the_missing_tokens_take() -> None:
    """What do you put in the Retry-After header? Capacity 10, 2 tokens/s, drained: retry_after for
    a request of cost 4 → 2.0s, and that request is allowed at t=2.
    [Accuracy: rate is exact over time]"""
    clock = ManualClock()
    bucket = TokenBucket(10, 2, clock=clock)
    assert bucket.allow(cost=10)

    assert bucket.retry_after(cost=4) == 2.0
    clock.set(2)
    assert bucket.allow(cost=4)


def test_case_14_clients_told_the_same_retry_after_mostly_fail_again() -> None:
    """Why does a correct Retry-After still cause a stampede? Capacity 10, 10 tokens/s, drained: 100
    rejected clients all return after the same 0.1s → 1 allowed, 99 rejected again. [Retry storm]"""
    clock = ManualClock()
    bucket = TokenBucket(10, 10, clock=clock)
    assert bucket.allow(cost=10)

    told = []
    for _ in range(100):
        assert not bucket.allow()
        told.append(bucket.retry_after())
    assert told == [0.1] * 100

    clock.set(0.1)
    answers = [bucket.allow() for _ in range(100)]
    assert answers.count(True) == 1
    assert answers.count(False) == 99


@pytest.mark.parametrize(
    ("policy", "expected"), [(FailPolicy.OPEN, 5), (FailPolicy.CLOSED, 0)], ids=["open", "closed"]
)
def test_case_15_a_limiter_outage_fails_open_or_closed(policy: FailPolicy, expected: int) -> None:
    """Fail open or fail closed? The limiter's backend is down and 5 requests arrive → 5 allowed
    under OPEN, 0 under CLOSED. [Limiter outage]"""
    backend = FlakyLimiter(TokenBucket(10, 1, clock=ManualClock()))
    backend.down = True
    limiter = GuardedLimiter(backend, policy)

    assert sum(limiter.allow() for _ in range(5)) == expected


def test_case_16_a_request_bigger_than_the_bucket_never_passes() -> None:
    """What about a request bigger than the bucket? Capacity 10, full: a request of cost 11
    → rejected, and its retry_after is infinity. [Burst: up to capacity]"""
    bucket = TokenBucket(10, 1, clock=ManualClock())

    assert not bucket.allow(cost=11)
    assert bucket.retry_after(cost=11) == math.inf


def test_case_17_frequent_polling_does_not_starve_the_refill() -> None:
    """Why lazy refill, and can frequent polling starve it? Capacity 1, 1 token/s, drained at t=0:
    requests at t=0.25, 0.5, 0.75 → rejected; at t=1.0 → allowed.
    [Accuracy: rate is exact over time]"""
    clock = ManualClock()
    bucket = TokenBucket(1, 1, clock=clock)
    assert bucket.allow()

    for t in (0.25, 0.5, 0.75):
        clock.set(t)
        assert not bucket.allow()
    clock.set(1.0)
    assert bucket.allow()
