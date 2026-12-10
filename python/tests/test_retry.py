import math
import random
from collections.abc import Callable

import pytest

from syslab.clock import ManualClock
from syslab.ratelimit import TokenBucket
from syslab.retry import (
    Backoff,
    Outcome,
    Rejected,
    RetryPolicy,
    Stop,
    constant,
    exponential,
    full_jitter,
    is_retryable,
    retry,
)
from syslab.retry.outage import OutageRun, simulate_outage


def half() -> float:
    return 0.5


def failing(errors: list[Exception], value: str = "ok") -> Callable[[], str]:
    """An op that raises each error in turn, then returns ``value``."""
    pending = list(errors)

    def op() -> str:
        if pending:
            raise pending.pop(0)
        return value

    return op


def run[T](op: Callable[[], T], policy: RetryPolicy, clock: ManualClock) -> Outcome[T]:
    return retry(op, policy, clock=clock, sleep=clock.advance, random=half)


# Backoff policies


def test_constant_waits_the_same_before_every_retry() -> None:
    assert [constant(0.5).delay(n, half) for n in (1, 2, 3)] == [0.5, 0.5, 0.5]


def test_exponential_doubles_each_retry() -> None:
    assert [exponential(0.1, cap=10).delay(n, half) for n in (1, 2, 3, 4)] == pytest.approx(
        [0.1, 0.2, 0.4, 0.8]
    )


def test_cap_bounds_the_exponential_wait() -> None:
    assert [exponential(1, cap=5).delay(n, half) for n in (1, 2, 3, 4, 5)] == [1, 2, 4, 5, 5]


def test_cap_holds_where_the_exponent_overflows_a_float() -> None:
    assert exponential(1, cap=30).delay(5000, half) == 30
    assert exponential(1).delay(5000, half) == math.inf


def test_full_jitter_draws_from_zero_to_the_capped_exponential() -> None:
    backoff = full_jitter(1, cap=5)
    assert backoff.delay(3, lambda: 0.0) == 0.0
    assert backoff.delay(3, half) == 2.0
    assert backoff.delay(10, half) == 2.5  # half of the cap, not of 2**9
    draws = random.Random(7)
    assert all(0 <= backoff.delay(4, draws.random) < 5 for _ in range(1000))


def test_invalid_backoff_rejected() -> None:
    with pytest.raises(ValueError):
        Backoff(-1)
    with pytest.raises(ValueError):
        Backoff(1, factor=0.5)
    with pytest.raises(ValueError):
        Backoff(1, cap=-1)
    with pytest.raises(ValueError):
        constant(1).delay(0, half)


# The retry loop


def test_success_on_the_first_call_neither_waits_nor_retries() -> None:
    clock = ManualClock()
    outcome = run(lambda: "ok", RetryPolicy(constant(1)), clock)
    assert (outcome.value, outcome.attempts, outcome.delays, outcome.stop) == (
        "ok",
        1,
        (),
        Stop.SUCCEEDED,
    )
    assert clock() == 0


def test_retryable_errors_are_retried_until_success() -> None:
    clock = ManualClock()
    op = failing([ConnectionError(), TimeoutError()])
    outcome = run(op, RetryPolicy(exponential(1), max_attempts=5), clock)
    assert outcome.ok and outcome.attempts == 3
    assert outcome.delays == (1.0, 2.0)
    assert clock() == outcome.elapsed == 3


def test_a_non_retryable_error_fails_on_the_first_call() -> None:
    clock = ManualClock()
    outcome = run(failing([ValueError("bad input")]), RetryPolicy(constant(1)), clock)
    assert (outcome.attempts, outcome.stop, outcome.delays) == (1, Stop.NOT_RETRYABLE, ())
    assert isinstance(outcome.error, ValueError)


def test_the_classifier_decides_what_is_retryable() -> None:
    assert is_retryable(ConnectionResetError()) and is_retryable(Rejected(1.0))
    assert not is_retryable(KeyError("x"))
    policy = RetryPolicy(constant(1), retryable=lambda e: isinstance(e, KeyError))
    clock = ManualClock()
    assert run(failing([KeyError("x")]), policy, clock).attempts == 2
    assert run(failing([ConnectionError()]), policy, clock).stop is Stop.NOT_RETRYABLE


def test_max_attempts_counts_the_first_call() -> None:
    clock = ManualClock()
    errors: list[Exception] = [ConnectionError() for _ in range(5)]
    outcome = run(failing(errors), RetryPolicy(constant(1), max_attempts=3), clock)
    assert (outcome.attempts, outcome.stop, len(outcome.delays)) == (3, Stop.MAX_ATTEMPTS, 2)
    once = run(failing([ConnectionError()]), RetryPolicy(constant(1), max_attempts=1), clock)
    assert (once.attempts, once.stop) == (1, Stop.MAX_ATTEMPTS)


def test_unwrap_returns_the_value_or_raises_the_last_error() -> None:
    clock = ManualClock()
    assert run(failing([ConnectionError()]), RetryPolicy(constant(1)), clock).unwrap() == "ok"
    last = TimeoutError("third")
    errors: list[Exception] = [ConnectionError(), ConnectionError(), last]
    outcome = run(failing(errors), RetryPolicy(constant(1)), clock)
    with pytest.raises(TimeoutError) as raised:
        outcome.unwrap()
    assert raised.value is last


def test_deadline_stops_before_a_wait_that_would_reach_it() -> None:
    clock = ManualClock()
    errors: list[Exception] = [ConnectionError() for _ in range(10)]
    policy = RetryPolicy(exponential(1), max_attempts=10, deadline=7)
    outcome = run(failing(errors), policy, clock)
    # calls at 0, 1, 3; the next wait (4s) would start a call at 7, the deadline itself
    assert (outcome.attempts, outcome.delays, outcome.stop) == (3, (1.0, 2.0), Stop.DEADLINE)
    assert clock() == 3


def test_deadline_counts_the_time_spent_inside_the_calls() -> None:
    clock = ManualClock()

    def slow() -> None:
        clock.advance(2)
        raise TimeoutError

    outcome = run(slow, RetryPolicy(constant(0.5), max_attempts=10, deadline=5), clock)
    # calls at 0 and 2.5, each 2s long; a third would start at 5
    assert (outcome.attempts, outcome.stop, outcome.elapsed) == (2, Stop.DEADLINE, 4.5)


def test_an_infinite_retry_after_gives_up_instead_of_sleeping_forever() -> None:
    clock = ManualClock()
    outcome = run(failing([Rejected(math.inf)]), RetryPolicy(constant(1)), clock)
    assert (outcome.attempts, outcome.stop) == (1, Stop.NOT_RETRYABLE)
    assert clock() == 0


def test_invalid_policy_rejected() -> None:
    with pytest.raises(ValueError):
        RetryPolicy(constant(1), max_attempts=0)
    with pytest.raises(ValueError):
        RetryPolicy(constant(1), deadline=0)


def test_base_exceptions_are_not_swallowed() -> None:
    def interrupted() -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run(interrupted, RetryPolicy(constant(1)), ManualClock())


def test_peak_counts_the_busiest_window_wherever_it_starts() -> None:
    # 0.05, 0.12 and 0.14 sit in one 100ms span (0.05-0.15) but straddle the 0.1 boundary
    run = OutageRun(calls=(0.05, 0.12, 0.14, 0.30), succeeded=0, outage_end=0.0)
    assert run.peak(0.1) == 3
    assert run.peak(0.1, since=0.1) == 2
    assert OutageRun(calls=(0.0, 0.1), succeeded=0, outage_end=0.0).peak(0.1) == 1  # half-open


# Failure switches: each test pins the failing side and the fixed side


def test_without_jitter_callers_synchronised_by_an_outage_return_in_one_wave() -> None:
    def wave(backoff: Backoff) -> int:
        outage = simulate_outage(
            RetryPolicy(backoff, max_attempts=10),
            clients=1000,
            outage_end=1.0,
            random=random.Random(42).random,
        )
        assert outage.succeeded == 1000
        return outage.peak(0.1, since=outage.outage_end)

    assert wave(exponential(0.1)) == 1000  # every caller, in the same 100ms
    assert wave(full_jitter(0.1)) < 200  # the same callers, spread out


def test_retrying_at_every_layer_multiplies_the_calls_at_the_bottom() -> None:
    def bottom_calls(retrying_layers: set[int], layers: int = 3) -> int:
        calls = 0
        clock = ManualClock()

        def dependency() -> None:
            nonlocal calls
            calls += 1
            raise ConnectionError

        def layer(n: int) -> Callable[[], None]:
            below = dependency if n == 0 else layer(n - 1)
            policy = RetryPolicy(constant(0.1), max_attempts=3 if n in retrying_layers else 1)
            return lambda: run(below, policy, clock).unwrap()

        with pytest.raises(ConnectionError):
            layer(layers - 1)()
        return calls

    assert bottom_calls({0, 1, 2}) == 27  # 3 x 3 x 3
    assert bottom_calls({2}) == 3


def test_retrying_a_non_idempotent_call_whose_response_was_lost_applies_it_twice() -> None:
    def charges(key: str | None) -> list[int]:
        ledger: list[int] = []
        seen: set[str] = set()

        def charge() -> None:
            if key is not None and key in seen:
                return
            ledger.append(100)
            if key is not None:
                seen.add(key)
            if len(ledger) == 1:
                raise TimeoutError("applied, response lost")

        assert run(charge, RetryPolicy(constant(0.1)), ManualClock()).ok
        return ledger

    assert charges(key=None) == [100, 100]
    assert charges(key="payment-1") == [100]


def test_without_a_deadline_the_retry_loop_outlives_its_caller() -> None:
    def calls_after(caller_timeout: float, deadline: float | None) -> int:
        clock = ManualClock()
        times: list[float] = []

        def call() -> None:
            times.append(clock())
            raise ConnectionError

        run(call, RetryPolicy(exponential(0.1), max_attempts=8, deadline=deadline), clock)
        return sum(t >= caller_timeout for t in times)

    assert calls_after(1.0, deadline=None) == 4  # at 1.5, 3.1, 6.3 and 12.7s
    assert calls_after(1.0, deadline=1.0) == 0


def test_ignoring_retry_after_hammers_the_limiter_where_honouring_it_waits_once() -> None:
    def rejected(honour: bool) -> int:
        clock = ManualClock()
        bucket = TokenBucket(1, 1, clock=clock)
        bucket.allow()
        refused = 0

        def call() -> None:
            nonlocal refused
            if not bucket.allow():
                refused += 1
                raise Rejected(bucket.retry_after())

        policy = RetryPolicy(constant(0.125), max_attempts=20, honour_retry_after=honour)
        outcome = run(call, policy, clock)
        assert outcome.ok and outcome.elapsed == 1.0  # both get in at the same moment
        return refused

    assert rejected(honour=False) == 8
    assert rejected(honour=True) == 1
