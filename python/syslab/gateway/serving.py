"""The queue in front of a model server: batching, a bound, and load shedding, in simulated time.

The server runs one batch at a time. A batch of ``n`` takes ``setup + per_item * n`` seconds and
every request in it finishes together, when the batch does. A batch starts when the server is idle
and either ``max_batch`` requests wait or the oldest has waited ``max_wait``. Nothing runs in the
background: ``simulate`` feeds arrivals to the queue and moves a ``ManualClock`` from event to
event. Shared by the demo, the tests and the benchmark.
"""

from __future__ import annotations

import math
import random
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from syslab.clock import Clock, ManualClock


@dataclass(frozen=True)
class BatchCost:
    """Seconds one batch of ``n`` takes: a fixed ``setup`` (loading weights, a kernel launch) plus
    ``per_item`` for each request. The setup is what batching amortises."""

    setup: float = 0.5
    per_item: float = 0.02

    def __call__(self, n: int) -> float:
        return self.setup + self.per_item * n


class ServingQueue:
    """``max_queue`` bounds the requests waiting (not the batch in service); ``None`` is unbounded.
    A request that arrives at a full queue is shed at once: ``submit`` returns ``False``.
    """

    def __init__(
        self,
        clock: Clock,
        *,
        max_batch: int,
        max_wait: float,
        max_queue: int | None = None,
        cost: BatchCost = BatchCost(),
    ) -> None:
        if max_batch < 1:
            raise ValueError("max_batch must be >= 1")
        if max_queue is not None and max_queue < 1:
            raise ValueError("max_queue must be >= 1, or None for unbounded")
        self._clock = clock
        self.max_batch = max_batch
        self.max_wait = max_wait
        self.max_queue = max_queue
        self._cost = cost
        self._waiting: deque[float] = deque()  # arrival times
        self._busy_until: float | None = None
        self.latencies: list[float] = []  # arrival to batch finish, per served request
        self.batches: list[int] = []
        self.shed = 0

    @property
    def depth(self) -> int:
        return len(self._waiting)

    def submit(self) -> bool:
        if self.max_queue is not None and len(self._waiting) >= self.max_queue:
            self.shed += 1
            return False
        self._waiting.append(self._clock())
        return True

    def poll(self) -> None:
        """Start a batch if the server is idle and one is due."""
        now = self._clock()
        if self._busy_until is not None and now >= self._busy_until:
            self._busy_until = None
        if self._busy_until is not None or not self._waiting:
            return
        # The same sum next_event returns: `now - oldest < max_wait` can round the other way at
        # that very instant, and the simulation would wait there forever.
        if len(self._waiting) < self.max_batch and now < self._waiting[0] + self.max_wait:
            return
        n = min(self.max_batch, len(self._waiting))
        finish = now + self._cost(n)
        for _ in range(n):
            self.latencies.append(finish - self._waiting.popleft())
        self.batches.append(n)
        self._busy_until = finish

    def next_event(self) -> float | None:
        """When ``poll`` next has something to do, or ``None`` when the queue is idle and empty."""
        if self._busy_until is not None:
            return self._busy_until
        if not self._waiting:
            return None
        if len(self._waiting) >= self.max_batch:
            return self._clock()
        return self._waiting[0] + self.max_wait


@dataclass(frozen=True)
class ServeRun:
    latencies: tuple[float, ...]  # one per served request
    shed: int
    batches: tuple[int, ...]
    finished_at: float

    def percentile(self, q: float) -> float:
        """Nearest-rank percentile of the served latencies, ``q`` in (0, 100]."""
        ordered = sorted(self.latencies)
        return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]

    @property
    def throughput(self) -> float:
        """Served requests per second, from the first arrival to the last batch finishing."""
        return len(self.latencies) / self.finished_at if self.finished_at else 0.0


def evenly(rate: float, duration: float) -> list[float]:
    """Arrivals ``1/rate`` apart for ``duration`` seconds."""
    return [i / rate for i in range(int(rate * duration))]


def poisson(rate: float, duration: float, rng: random.Random) -> list[float]:
    """Arrivals with exponential gaps of mean ``1/rate``, drawn from ``rng`` (seed it)."""
    times: list[float] = []
    t = rng.expovariate(rate)
    while t < duration:
        times.append(t)
        t += rng.expovariate(rate)
    return times


def simulate(
    arrivals: Sequence[float],
    *,
    max_batch: int,
    max_wait: float,
    max_queue: int | None = None,
    cost: BatchCost = BatchCost(),
) -> ServeRun:
    """Feed sorted ``arrivals`` to a ``ServingQueue`` and run it until everything is served."""
    clock = ManualClock()
    queue = ServingQueue(
        clock, max_batch=max_batch, max_wait=max_wait, max_queue=max_queue, cost=cost
    )
    i = 0
    while True:
        due = queue.next_event()
        if i < len(arrivals) and (due is None or arrivals[i] <= due):
            clock.set(arrivals[i])
            queue.submit()
            i += 1
        elif due is not None:
            clock.set(due)
        else:
            break
        queue.poll()
    return ServeRun(tuple(queue.latencies), queue.shed, tuple(queue.batches), clock())
