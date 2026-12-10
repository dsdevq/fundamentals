import math
from collections.abc import Callable

import pytest

from syslab.clock import Clock, ManualClock, SkewedClock
from syslab.ratelimit import SlidingWindowLimiter, TokenBucket
from syslab.ratelimit_faults import FixedWindow


def test_allows_limit_then_rejects() -> None:
    w = SlidingWindowLimiter(3, 10, clock=ManualClock())
    assert [w.allow() for _ in range(4)] == [True, True, True, False]


def test_boundary_request_leaves_window_exactly_at_t_plus_window() -> None:
    clock = ManualClock()
    w = SlidingWindowLimiter(1, 10, clock=clock)
    assert w.allow()
    clock.set(9.999)
    assert not w.allow()
    clock.set(10)
    assert w.allow()


def test_is_exact_across_a_fixed_window_boundary() -> None:
    # A fixed window of 10s would allow 3 at t=9 and 3 more at t=11 (6 in 2s). Not here.
    clock = ManualClock()
    w = SlidingWindowLimiter(3, 10, clock=clock)
    clock.set(9)
    assert [w.allow() for _ in range(3)] == [True] * 3
    clock.set(11)
    assert not w.allow()
    clock.set(19)
    assert w.allow()


def test_fixed_window_variant_allows_twice_the_limit_across_a_boundary_unlike_the_log() -> None:
    accepted: list[int] = []
    for make in (FixedWindow, SlidingWindowLimiter):
        clock = ManualClock()
        w = make(5, 1.0, clock=clock)
        clock.set(0.9)
        before = sum(w.allow() for _ in range(10))
        clock.set(1.0)  # 0.1s later: a new fixed window, the same sliding one
        accepted.append(before + sum(w.allow() for _ in range(10)))
    assert accepted == [10, 5]


def test_n_per_process_limiters_allow_n_times_the_limit_where_one_shared_allows_it_once() -> None:
    clock = ManualClock()
    servers = [SlidingWindowLimiter(5, 1.0, clock=clock) for _ in range(3)]
    shared = SlidingWindowLimiter(5, 1.0, clock=clock)
    assert sum(servers[i % 3].allow() for i in range(30)) == 15  # N * L
    assert sum(shared.allow() for _ in range(30)) == 5


def test_rejected_requests_are_not_recorded() -> None:
    clock = ManualClock()
    w = SlidingWindowLimiter(1, 10, clock=clock)
    assert w.allow()
    clock.set(5)
    assert not w.allow()  # must not push the window forward
    clock.set(10)
    assert w.allow()


def test_limit_zero_and_one() -> None:
    assert not SlidingWindowLimiter(0, 1, clock=ManualClock()).allow()
    assert SlidingWindowLimiter(0, 1, clock=ManualClock()).retry_after() == math.inf
    w = SlidingWindowLimiter(1, 1, clock=ManualClock())
    assert w.allow() and not w.allow()


def test_retry_after() -> None:
    clock = ManualClock()
    w = SlidingWindowLimiter(1, 10, clock=clock)
    assert w.retry_after() == 0
    w.allow()
    clock.set(4)
    assert w.retry_after() == pytest.approx(6)


def test_clock_backwards_freezes_time_and_never_loosens() -> None:
    clock = ManualClock(100)
    w = SlidingWindowLimiter(2, 10, clock=clock)
    assert w.allow() and w.allow()
    clock.set(0)  # stepped back 100s
    assert not w.allow()
    clock.set(105)
    assert not w.allow()
    clock.set(110)
    assert w.allow()


@pytest.mark.xfail(
    strict=True,
    reason="owed by #11: retry_after measures the wait in frozen time, not on the clock; "
    "syslab/ratelimit/ is a guarded reference path the agent does not edit",
)
def test_retry_after_a_clock_step_back_is_the_wait_until_the_clock_catches_up() -> None:
    clock = ManualClock(10_000)
    w = SlidingWindowLimiter(1, 10, clock=clock)
    assert w.allow()
    clock.set(2_000)  # stepped back 8000s: the request at 10_000 leaves the window at 10_010
    wait = w.retry_after()
    clock.set(2_000 + wait - 0.001)
    assert not w.allow()
    clock.set(2_000 + wait)
    assert w.allow()


def test_memory_is_bounded_by_limit() -> None:
    clock = ManualClock()
    w = SlidingWindowLimiter(5, 10, clock=clock)
    for i in range(1000):
        clock.set(i * 0.01)
        w.allow()
    assert len(w._stamps) <= 5


def test_invalid_args() -> None:
    with pytest.raises(ValueError):
        SlidingWindowLimiter(-1, 1)
    with pytest.raises(ValueError):
        SlidingWindowLimiter(1, 0)


def test_forward_skew_expires_the_window_early_and_lets_a_burst_through() -> None:
    clock = SkewedClock(ManualClock())
    w = SlidingWindowLimiter(2, 10, clock=clock)
    assert w.allow() and w.allow() and not w.allow()
    clock.skew(+3600)  # a wall-clock step forward: every logged request looks ancient
    assert w.allow() and w.allow()


@pytest.mark.parametrize(
    ("make", "with_step_back"),
    [
        (lambda c: TokenBucket(5, 1, clock=c), [5, 5, 0, 5]),
        (lambda c: SlidingWindowLimiter(5, 5.0, clock=c), [5, 5, 0, 0]),
    ],
    ids=["bucket", "window"],
)
def test_skew_back_costs_the_bucket_one_refill_but_freezes_the_window_until_the_clock_catches_up(
    make: Callable[[Clock], TokenBucket | SlidingWindowLimiter], with_step_back: list[int]
) -> None:
    # Both limiters drain 5 per 5s, so without the step every count is 5.
    for step_back, expected in ((False, [5, 5, 5, 5]), (True, with_step_back)):
        base = ManualClock()
        clock = SkewedClock(base)
        lim = make(clock)
        allowed = [sum(lim.allow() for _ in range(5))]
        clock.skew(+3600)  # a whole fresh burst, though no real time passed
        allowed.append(sum(lim.allow() for _ in range(5)))
        base.advance(5)
        if step_back:
            clock.skew(-7200)  # now behind every time the limiter recorded
        allowed.append(sum(lim.allow() for _ in range(5)))
        base.advance(5)
        allowed.append(sum(lim.allow() for _ in range(5)))
        assert allowed == expected, f"step_back={step_back}"
