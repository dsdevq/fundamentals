"""Retry with backoff: one entry point, ``retry(op, policy)``, and the policy it reads.

Every dependency on time and chance is passed in: ``clock=`` for the deadline, ``sleep=`` for the
wait, ``random=`` for jitter. Tests pass a ``ManualClock`` and its ``advance`` as the sleep, so no
test waits for real and every run is the same. Nothing is printed: the caller gets an ``Outcome``.
"""

from __future__ import annotations

import enum
import math
import random as _random
import time
from collections.abc import Callable
from dataclasses import dataclass

from syslab.clock import Clock, monotonic
from syslab.retry.backoff import Backoff, Random

Sleep = Callable[[float], None]


class Rejected(Exception):
    """The dependency refused the call and said when to come back (a 429 with Retry-After)."""

    def __init__(self, retry_after: float) -> None:
        super().__init__(f"rejected, retry after {retry_after}s")
        self.retry_after = retry_after


def is_retryable(error: Exception) -> bool:
    """The default classifier: a lost connection, a timeout or a rejection may pass next time.

    Anything else (a bad argument, a 404, a failed validation) fails the same way again, so
    retrying it only adds load.
    """
    return isinstance(error, ConnectionError | TimeoutError | Rejected)


@dataclass(frozen=True)
class RetryPolicy:
    """When to try again and how long to wait.

    ``max_attempts`` counts the first call: 3 means one call and up to two retries. ``deadline`` is
    the overall budget in seconds from the first call; no attempt starts at or after it. ``None``
    means no deadline. ``honour_retry_after`` waits at least a ``Rejected`` error's
    ``retry_after`` instead of only the backoff.
    """

    backoff: Backoff
    max_attempts: int = 3
    deadline: float | None = None
    retryable: Callable[[Exception], bool] = is_retryable
    honour_retry_after: bool = True

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1 (it counts the first call)")
        if self.deadline is not None and self.deadline <= 0:
            raise ValueError("deadline must be > 0, or None for no deadline")


class Stop(enum.Enum):
    """Why ``retry`` returned."""

    SUCCEEDED = "succeeded"
    NOT_RETRYABLE = "not retryable"  # the classifier said no, or the dependency said "never"
    MAX_ATTEMPTS = "max attempts"
    DEADLINE = "deadline"  # the next attempt would start at or after the deadline


@dataclass(frozen=True)
class Outcome[T]:
    """What happened: the value or the last error, and how much it cost to get there."""

    value: T | None
    error: Exception | None
    attempts: int
    delays: tuple[float, ...]  # the waits between attempts, in order
    elapsed: float  # clock time from the first call to the return
    stop: Stop

    @property
    def ok(self) -> bool:
        return self.error is None

    def unwrap(self) -> T:
        """The value, or raise the last error (how a layer above sees the failure)."""
        if self.error is not None:
            raise self.error
        return self.value  # type: ignore[return-value]  # T itself may be Optional


def retry[T](
    op: Callable[[], T],
    policy: RetryPolicy,
    *,
    clock: Clock = monotonic,
    sleep: Sleep = time.sleep,
    random: Random = _random.random,
) -> Outcome[T]:
    """Call ``op`` until it succeeds or ``policy`` says stop. Never raises ``op``'s errors."""
    start = clock()
    delays: list[float] = []
    attempt = 0

    def done(value: T | None, error: Exception | None, stop: Stop) -> Outcome[T]:
        return Outcome(value, error, attempt, tuple(delays), clock() - start, stop)

    while True:
        attempt += 1
        try:
            value = op()
        except Exception as error:  # every error goes to the classifier, which decides
            last = error
        else:
            return done(value, None, Stop.SUCCEEDED)

        if not policy.retryable(last):
            return done(None, last, Stop.NOT_RETRYABLE)
        if attempt >= policy.max_attempts:
            return done(None, last, Stop.MAX_ATTEMPTS)
        wait = policy.backoff.delay(attempt, random)
        if policy.honour_retry_after and isinstance(last, Rejected):
            wait = max(wait, last.retry_after)
        if math.isinf(wait):  # the limiter says the call can never pass (cost > capacity)
            return done(None, last, Stop.NOT_RETRYABLE)
        if policy.deadline is not None and clock() - start + wait >= policy.deadline:
            return done(None, last, Stop.DEADLINE)
        sleep(wait)
        delays.append(wait)
