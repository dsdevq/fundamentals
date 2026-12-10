import math
from collections.abc import Callable

import pytest

from syslab.clock import Clock, ManualClock, SkewedClock
from syslab.ratelimit import SlidingWindowLimiter, TokenBucket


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
    "make",
    [
        lambda c: TokenBucket(5, 1, clock=c),
        lambda c: SlidingWindowLimiter(5, 5.0, clock=c),
    ],
    ids=["bucket", "window"],
)
def test_skew_forward_refills_a_drained_limiter_and_skew_back_leaves_it_rejecting(
    make: Callable[[Clock], TokenBucket | SlidingWindowLimiter],
) -> None:
    clock = SkewedClock(ManualClock())
    lim = make(clock)
    assert sum(lim.allow() for _ in range(5)) == 5
    clock.skew(+3600)  # a whole fresh burst, though no real time passed
    assert sum(lim.allow() for _ in range(5)) == 5
    clock.skew(-7200)  # now behind every timestamp the limiter recorded
    assert sum(lim.allow() for _ in range(5)) == 0
