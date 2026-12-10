"""A load model for the retry storm: many callers, one dependency, one outage.

Every caller makes its first call at t=0, the instant the outage starts, which is what
synchronises them. The dependency fails every call before ``outage_end`` and accepts every call
from then on; it has no capacity of its own, so each caller's run is independent and is simulated
on its own ``ManualClock``. What comes back is the time of every call that reached the dependency,
which is the load it would have seen. Shared by the demo, the tests and the benchmark.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from syslab.clock import ManualClock
from syslab.retry.backoff import Random
from syslab.retry.policy import RetryPolicy, retry


@dataclass(frozen=True)
class OutageRun:
    calls: tuple[float, ...]  # when each call reached the dependency, sorted
    succeeded: int  # callers that got through before their policy gave up
    outage_end: float

    def peak(self, window: float, *, since: float = 0.0) -> int:
        """The most calls in any one ``window``-long bin (bins start at 0, ``window``, ...),
        counting only calls at or after ``since``. ``since=outage_end`` is the wave that meets the
        dependency as it comes back.
        """
        bins = Counter(math.floor(t / window) for t in self.calls if t >= since)
        return max(bins.values(), default=0)

    def during(self) -> int:
        """Calls that reached the dependency while it was down."""
        return sum(t < self.outage_end for t in self.calls)

    def after(self) -> int:
        """Calls from the moment it came back."""
        return len(self.calls) - self.during()


def simulate_outage(
    policy: RetryPolicy, *, clients: int, outage_end: float, random: Random
) -> OutageRun:
    """Run ``clients`` callers under ``policy`` against a dependency down until ``outage_end``."""
    calls: list[float] = []
    succeeded = 0
    for _ in range(clients):
        clock = ManualClock()

        def call(clock: ManualClock = clock) -> None:
            calls.append(clock())
            if clock() < outage_end:
                raise ConnectionError("dependency down")

        outcome = retry(call, policy, clock=clock, sleep=clock.advance, random=random)
        succeeded += outcome.ok
    return OutageRun(tuple(sorted(calls)), succeeded, outage_end)
