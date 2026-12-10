"""Backoff: how long to wait before the next attempt.

One small value object covers the four policies the README compares: constant, exponential,
exponential with full jitter, and a cap on either. The randomness is passed in, so a test or a
simulation that seeds it gets the same delays every run.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

Random = Callable[[], float]
"""A zero-argument callable returning a float in [0, 1), like ``random.random``."""


@dataclass(frozen=True)
class Backoff:
    """Wait ``min(cap, base * factor ** (retry - 1))`` before retry number ``retry`` (from 1).

    ``factor=1`` is a constant wait. ``jitter=True`` is full jitter: the wait is drawn uniformly
    from ``[0, that value)``, so callers that failed together stop retrying together.
    """

    base: float
    factor: float = 2.0
    cap: float = math.inf
    jitter: bool = False

    def __post_init__(self) -> None:
        if self.base < 0:
            raise ValueError("base must be >= 0")
        if self.factor < 1:
            raise ValueError("factor must be >= 1 (a shrinking wait is not a backoff)")
        if self.cap < 0:
            raise ValueError("cap must be >= 0")

    def delay(self, retry: int, random: Random) -> float:
        """Seconds to wait before retry number ``retry``; the first retry is 1."""
        if retry < 1:
            raise ValueError("retry counts from 1: the first attempt has no wait")
        try:
            grown = self.base * self.factor ** (retry - 1)
        except OverflowError:  # factor ** 2000 does not fit a float; the cap still applies
            grown = math.inf
        ceiling = min(self.cap, grown)
        return random() * ceiling if self.jitter else ceiling


def constant(delay: float) -> Backoff:
    """The same wait before every retry."""
    return Backoff(delay, factor=1.0)


def exponential(base: float, factor: float = 2.0, cap: float = math.inf) -> Backoff:
    """``base``, ``base * factor``, ``base * factor**2``, ... up to ``cap``. No jitter."""
    return Backoff(base, factor, cap)


def full_jitter(base: float, factor: float = 2.0, cap: float = math.inf) -> Backoff:
    """Exponential up to ``cap``, then a uniform draw from ``[0, that)``."""
    return Backoff(base, factor, cap, jitter=True)
