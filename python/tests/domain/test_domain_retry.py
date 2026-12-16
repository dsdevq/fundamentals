"""Owner-blessed cases 24-31: retry with backoff (fundamentals#7, exercise 5).

Each docstring is the blessed line, and the expected values are typed from it.
Agents do not edit this folder.
"""

from collections.abc import Callable

import pytest

from syslab.clock import ManualClock
from syslab.retry import (
    Backoff,
    Outcome,
    Rejected,
    RetryPolicy,
    Stop,
    constant,
    exponential,
    full_jitter,
    retry,
)


def always_failing(
    policy: RetryPolicy, random: Callable[[], float] = lambda: 0.0
) -> tuple[list[float], Outcome[None]]:
    """Run ``policy`` from t=0 against a call that never succeeds; return the call times too."""
    clock = ManualClock()
    calls: list[float] = []

    def op() -> None:
        calls.append(clock())
        raise ConnectionError("down")

    return calls, retry(op, policy, clock=clock, sleep=clock.advance, random=random)


def test_case_24_exponential_waits_up_to_the_cap() -> None:
    """What are the actual waits? Exponential from 1s, factor 2, cap 5s, 5 attempts: the call fails
    4 times then succeeds → waits of 1, 2, 4, 5s. [Constant vs exponential]"""
    clock = ManualClock()
    calls = 0
    waits: list[float] = []

    def op() -> str:
        nonlocal calls
        calls += 1
        if calls <= 4:
            raise ConnectionError("down")
        return "ok"

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock.advance(seconds)

    policy = RetryPolicy(exponential(1, factor=2, cap=5), max_attempts=5)
    outcome = retry(op, policy, clock=clock, sleep=sleep)

    assert outcome.stop is Stop.SUCCEEDED
    assert waits == [1, 2, 4, 5]


@pytest.mark.parametrize(
    ("backoff", "draw", "retries_at"),
    [
        (exponential(4), 0.25, 4),
        (exponential(4), 0.75, 4),
        (full_jitter(4), 0.25, 1),
        (full_jitter(4), 0.75, 3),
    ],
    ids=["no-jitter-first", "no-jitter-second", "jitter-first", "jitter-second"],
)
def test_case_25_jitter_separates_callers_that_failed_together(
    backoff: Backoff, draw: float, retries_at: float
) -> None:
    """Why does backoff without jitter still storm? Two callers fail together at t=0, backoff 4s:
    without jitter both retry at t=4; with full jitter and draws of 0.25 and 0.75 they retry at t=1
    and t=3. [Retry storm]"""
    calls, _ = always_failing(RetryPolicy(backoff, max_attempts=2), random=lambda: draw)

    assert calls == [0, retries_at]


@pytest.mark.parametrize(
    ("attempts_per_layer", "calls_reaching"),
    [((3, 3, 3), 27), ((3, 1, 1), 3)],
    ids=["every-layer", "top-only"],
)
def test_case_26_retries_multiply_across_layers(
    attempts_per_layer: tuple[int, int, int], calls_reaching: int
) -> None:
    """Which layer should retry? The dependency is down under 3 layers of 3 attempts → 27 calls
    reach it; with only the top layer retrying → 3. [Retry amplification]"""
    calls = 0

    def dependency() -> None:
        nonlocal calls
        calls += 1
        raise ConnectionError("down")

    def layer(below: Callable[[], None], attempts: int) -> Callable[[], None]:
        policy = RetryPolicy(constant(0), max_attempts=attempts)
        return lambda: retry(below, policy, clock=ManualClock(), sleep=lambda _: None).unwrap()

    top: Callable[[], None] = dependency
    for attempts in reversed(attempts_per_layer):
        top = layer(top, attempts)

    with pytest.raises(ConnectionError):
        top()
    assert calls == calls_reaching


@pytest.mark.parametrize(("key", "charges"), [(None, 2), ("payment-1", 1)], ids=["no-key", "key"])
def test_case_27_retrying_after_a_lost_response_charges_twice(
    key: str | None, charges: int
) -> None:
    """When is a retry a double charge? The charge succeeds but its response times out, and the
    client retries → 2 charges without an idempotency key, 1 with one. [Non-idempotent retry]"""
    charged: list[str | None] = []
    calls = 0

    def charge() -> None:
        nonlocal calls
        calls += 1
        if key is None or key not in charged:
            charged.append(key)
        if calls == 1:
            raise TimeoutError("response lost")

    outcome = retry(charge, RetryPolicy(constant(0)), clock=ManualClock(), sleep=lambda _: None)

    assert outcome.stop is Stop.SUCCEEDED
    assert len(charged) == charges


def test_case_28_a_deadline_bounds_time_where_max_attempts_bounds_calls() -> None:
    """What does a deadline bound that max attempts does not? Always failing, constant 4s wait, 8
    attempts: with a 10s deadline → calls at t=0, 4, 8, then it stops at t=8 instead of sleeping;
    with no deadline → all 8 calls, the last at t=28. [No deadline]"""
    calls, outcome = always_failing(RetryPolicy(constant(4), max_attempts=8, deadline=10))
    assert calls == [0, 4, 8]
    assert outcome.stop is Stop.DEADLINE
    assert outcome.elapsed == 8

    calls, outcome = always_failing(RetryPolicy(constant(4), max_attempts=8))
    assert len(calls) == 8
    assert calls[-1] == 28


@pytest.mark.parametrize(("honour", "wait"), [(True, 5), (False, 1)], ids=["honour", "ignore"])
def test_case_29_retry_after_beats_a_shorter_backoff(honour: bool, wait: float) -> None:
    """You get a 429 with Retry-After 5 and your own backoff says 1s: how long do you wait? → 5s
    when honouring retry_after, 1s when ignoring it. [Ignoring retry_after]"""
    clock = ManualClock()
    calls = 0

    def op() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise Rejected(retry_after=5)

    policy = RetryPolicy(constant(1), max_attempts=2, honour_retry_after=honour)
    outcome = retry(op, policy, clock=clock, sleep=clock.advance)

    assert outcome.delays == (wait,)


def test_case_30_a_validation_error_is_not_retried() -> None:
    """What do you do with a 400? The call raises a validation error, 5 attempts allowed → 1 call,
    no wait, the error comes back as not retryable. [Retrying a permanent error]"""
    error = ValueError("amount must be positive")
    calls = 0

    def op() -> None:
        nonlocal calls
        calls += 1
        raise error

    waits: list[float] = []
    policy = RetryPolicy(constant(1), max_attempts=5)
    outcome = retry(op, policy, clock=ManualClock(), sleep=waits.append)

    assert calls == 1
    assert waits == []
    assert outcome.error is error
    assert outcome.stop is Stop.NOT_RETRYABLE


def test_case_31_a_backward_clock_step_overruns_the_deadline() -> None:
    """Why a monotonic clock for a deadline? Always failing, constant 4s wait, 6 attempts, 10s
    deadline: the clock steps back 100s during the first wait → all 6 calls run, the last 20 real
    seconds in. [Clock steps]"""
    wall = ManualClock()
    real = ManualClock()
    calls: list[float] = []

    def op() -> None:
        calls.append(real())
        raise ConnectionError("down")

    def sleep(seconds: float) -> None:
        wall.advance(seconds)
        if real() == 0:
            wall.advance(-100)
        real.advance(seconds)

    retry(op, RetryPolicy(constant(4), max_attempts=6, deadline=10), clock=wall, sleep=sleep)

    assert len(calls) == 6
    assert calls[-1] == 20
