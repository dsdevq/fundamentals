"""Flip a failure switch on retry with backoff and watch what happens.

Each switch runs the failing side, then the fixed side, one line each.

python demos/retry_demo.py --switch retry-storm
python demos/retry_demo.py --switch amplification
python demos/retry_demo.py --switch non-idempotent
python demos/retry_demo.py --switch no-deadline
python demos/retry_demo.py --switch ignore-retry-after
"""

from __future__ import annotations

import argparse
import contextlib
import random
from collections.abc import Callable, Sequence

from syslab.clock import ManualClock
from syslab.ratelimit import TokenBucket
from syslab.retry import Backoff, Rejected, RetryPolicy, constant, exponential, full_jitter, retry
from syslab.retry.outage import simulate_outage


def retry_storm() -> tuple[int, int]:
    """1000 callers, a 1s outage. Returns the most calls in any 100ms once the dependency is back
    (no jitter, full jitter)."""

    def wave(name: str, backoff: Backoff) -> int:
        run = simulate_outage(
            RetryPolicy(backoff, max_attempts=10),
            clients=1000,
            outage_end=1.0,
            random=random.Random(42).random,
        )
        peak = run.peak(0.1, since=run.outage_end)
        print(
            f"{name:<33} 1000 callers, 1s outage: {run.during()} calls during it, "
            f"then at most {peak} in any 100ms after it ({run.succeeded} got through)"
        )
        return peak

    return (
        wave("exponential 0.1s x2, no jitter", exponential(0.1)),
        wave("exponential 0.1s x2, full jitter", full_jitter(0.1)),
    )


def amplification(layers: int = 3, attempts: int = 3) -> tuple[int, int]:
    """A dependency that is down, behind 3 layers. Returns the calls that reach it (every layer
    retries, only the top layer retries)."""

    def bottom_calls(name: str, retrying: set[int]) -> int:
        calls = 0
        clock = ManualClock()

        def dependency() -> None:
            nonlocal calls
            calls += 1
            raise ConnectionError("down")

        def layer(n: int) -> Callable[[], None]:
            below = dependency if n == 0 else layer(n - 1)
            policy = RetryPolicy(constant(0.1), max_attempts=attempts if n in retrying else 1)
            return lambda: retry(below, policy, clock=clock, sleep=clock.advance).unwrap()

        with contextlib.suppress(ConnectionError):  # every layer gives up; what did it cost?
            layer(layers - 1)()
        print(f"{layers} layers, {name:<32} -> {calls} calls reach the dependency")
        return calls

    return (
        bottom_calls(f"every layer retries x{attempts}", set(range(layers))),
        bottom_calls(f"only the top layer retries x{attempts}", {layers - 1}),
    )


def non_idempotent() -> tuple[int, int]:
    """The first charge lands, its response is lost, the client retries. Returns how many times
    the card is charged (no idempotency key, one key per payment)."""

    def charges(name: str, key: str | None) -> int:
        ledger: list[int] = []
        seen: dict[str, int] = {}
        clock = ManualClock()

        def charge(amount: int) -> int:
            if key is not None and key in seen:
                return seen[key]  # already done: answer again, do not charge again
            ledger.append(amount)
            if key is not None:
                seen[key] = len(ledger)
            if len(ledger) == 1:
                raise TimeoutError("charge applied, response lost")
            return len(ledger)

        retry(lambda: charge(100), RetryPolicy(constant(0.1)), clock=clock, sleep=clock.advance)
        print(f"{name:<31} -> card charged {len(ledger)} time(s): {ledger}")
        return len(ledger)

    # the key is made once per payment, outside the retry loop, so every attempt carries it
    return charges("no idempotency key", None), charges("one idempotency key per payment", "p-1")


def no_deadline(caller_timeout: float = 1.0) -> tuple[int, int]:
    """The caller gives up after 1s; the dependency stays down. Returns the calls made after the
    caller left (no deadline, a deadline equal to the caller's timeout)."""

    def late_calls(name: str, deadline: float | None) -> int:
        clock = ManualClock()
        times: list[float] = []

        def call() -> None:
            times.append(clock())
            raise ConnectionError("down")

        policy = RetryPolicy(exponential(0.1), max_attempts=8, deadline=deadline)
        outcome = retry(call, policy, clock=clock, sleep=clock.advance)
        late = sum(t >= caller_timeout for t in times)
        print(
            f"{name:<15} caller left at {caller_timeout}s; loop ran {outcome.elapsed:.1f}s, "
            f"{late} of {outcome.attempts} calls after the caller left ({outcome.stop.value})"
        )
        return late

    return late_calls("no deadline", None), late_calls(
        f"deadline {caller_timeout}s", caller_timeout
    )


def ignore_retry_after() -> tuple[int, int]:
    """A drained limiter (1 token, 1/s) says retry after 1s; the client's backoff is 0.125s.
    Returns the rejected calls (ignoring retry_after, honouring it)."""

    def rejected(name: str, honour: bool) -> int:
        clock = ManualClock()
        bucket = TokenBucket(1, 1, clock=clock)
        bucket.allow()  # another client took the last token
        refused = 0

        def call() -> None:
            nonlocal refused
            if not bucket.allow():
                refused += 1
                raise Rejected(bucket.retry_after())

        policy = RetryPolicy(constant(0.125), max_attempts=20, honour_retry_after=honour)
        outcome = retry(call, policy, clock=clock, sleep=clock.advance)
        print(f"{name:<22} -> {refused} rejected call(s), in at t={outcome.elapsed:.3f}s")
        return refused

    return rejected("ignoring retry_after", False), rejected("honouring retry_after", True)


SWITCHES: dict[str, Callable[[], tuple[int, int]]] = {
    "retry-storm": retry_storm,
    "amplification": amplification,
    "non-idempotent": non_idempotent,
    "no-deadline": no_deadline,
    "ignore-retry-after": ignore_retry_after,
}


def main(argv: Sequence[str] | None = None) -> tuple[int, int]:
    """Run one switch; return (failing side, fixed side) so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--switch", required=True, choices=list(SWITCHES))
    a = ap.parse_args(argv)
    return SWITCHES[a.switch]()


if __name__ == "__main__":
    main()
