"""Owner-blessed cases 18-23: sliding-window limiter (fundamentals#7, exercise 5).

Each docstring is the blessed line, and the expected values are typed from it.
Agents do not edit this folder.
"""

from syslab.clock import ManualClock
from syslab.ratelimit import SlidingWindowLimiter


def allowed(limiter: SlidingWindowLimiter, requests: int) -> int:
    return sum(limiter.allow() for _ in range(requests))


def test_case_18_no_double_burst_across_a_window_boundary() -> None:
    """Why not a fixed-window counter? Limit 5 per 10s: 5 requests at t=9 are allowed → 5 more at
    t=11 are all rejected; 5 at t=19 are allowed. [Burst at the edge]"""
    clock = ManualClock(9)
    limiter = SlidingWindowLimiter(5, 10, clock=clock)

    assert allowed(limiter, 5) == 5
    clock.set(11)
    assert allowed(limiter, 5) == 0
    clock.set(19)
    assert allowed(limiter, 5) == 5


def test_case_19_a_slot_frees_exactly_one_window_after_its_request() -> None:
    """When exactly does a slot free up? Limit 1 per 10s, one allowed at t=0: a request at t=9.5
    → rejected; at t=10 → allowed. [Accuracy: exact per window]"""
    clock = ManualClock()
    limiter = SlidingWindowLimiter(1, 10, clock=clock)
    assert limiter.allow()

    clock.set(9.5)
    assert not limiter.allow()
    clock.set(10)
    assert limiter.allow()


def test_case_20_rejected_requests_do_not_lock_the_client_out() -> None:
    """Does a client that keeps hammering lock itself out? Limit 2 per 10s: 2 allowed at t=0, 100
    rejected at t=5 → 2 allowed at t=10, because rejections are not recorded. [Memory: O(limit)]"""
    clock = ManualClock()
    limiter = SlidingWindowLimiter(2, 10, clock=clock)
    assert allowed(limiter, 2) == 2

    clock.set(5)
    assert allowed(limiter, 100) == 0
    clock.set(10)
    assert allowed(limiter, 2) == 2


def test_case_21_a_forward_clock_step_empties_the_window() -> None:
    """What does a forward clock step do here? Limit 5 per 60s, full at t=0: clock steps +1h → 5
    more are allowed at once. [Clock forward jump]"""
    clock = ManualClock()
    limiter = SlidingWindowLimiter(5, 60, clock=clock)
    assert allowed(limiter, 5) == 5
    assert not limiter.allow()

    clock.advance(3600)

    assert allowed(limiter, 5) == 5


def test_case_22_a_backward_clock_step_freezes_the_window() -> None:
    """Why is a backward step worse for the window than for the bucket? Limit 1 per 10s, one allowed
    at t=100: clock steps to 40 → rejected with retry_after 70s; still rejected at t=109; allowed at
    t=110. [Clock backward jump]"""
    clock = ManualClock(100)
    limiter = SlidingWindowLimiter(1, 10, clock=clock)
    assert limiter.allow()

    clock.set(40)
    assert not limiter.allow()
    assert limiter.retry_after() == 70
    clock.set(109)
    assert not limiter.allow()
    clock.set(110)
    assert limiter.allow()


def test_case_23_per_server_limiters_multiply_the_limit() -> None:
    """You scale to 3 servers: what is your real limit? Limit 5 per 60s, 30 requests round robin at
    t=0 → 15 allowed with a limiter per server, 5 with one shared limiter. [Distributed use]"""
    clock = ManualClock()
    per_server = [SlidingWindowLimiter(5, 60, clock=clock) for _ in range(3)]
    shared = SlidingWindowLimiter(5, 60, clock=clock)

    assert sum(per_server[n % 3].allow() for n in range(30)) == 15
    assert allowed(shared, 30) == 5
