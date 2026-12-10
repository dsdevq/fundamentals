"""A fleet of workers draining one queue, in simulated time: the benchmark's load model.

Every job takes a drawn time to run; a few are slow. A worker applies the effect when its job
finishes, then acks, except that with probability ``crash_rate`` it crashes between the two (and
restarts at once, idle). The clock is a ``ManualClock`` that jumps from one event to the next (a
job finishing, a lease running out, a redelivery coming due), so a run of thousands of jobs takes
milliseconds and gives the same numbers on every machine.
"""

from __future__ import annotations

import heapq
import random as _random
from collections import Counter
from dataclasses import dataclass

from syslab.clock import ManualClock
from syslab.jobqueue.consumer import Consumer, DedupeStore
from syslab.jobqueue.queue import Job, JobQueue, Lease
from syslab.retry import constant


@dataclass(frozen=True)
class FleetRun:
    jobs: int
    deliveries: int
    effects: int  # times a handler ran; more than ``jobs`` means duplicate effects
    unapplied: int  # jobs whose effect never ran (dead-lettered before any delivery finished)
    dead_letters: int
    makespan: float  # simulated seconds until the queue was empty and every worker idle

    @property
    def duplicates(self) -> int:
        return self.effects - (self.jobs - self.unapplied)

    @property
    def throughput(self) -> float:
        """Jobs whose effect ran, per simulated second."""
        return (self.jobs - self.unapplied) / self.makespan


def run_fleet(
    *,
    lease: float,
    jobs: int = 2000,
    workers: int = 20,
    crash_rate: float = 0.02,
    slow_rate: float = 0.05,
    dedupe: bool,
    max_deliveries: int | None = 5,
    seed: int = 1,
) -> FleetRun:
    """Drain ``jobs`` with ``workers``, each lease ``lease`` seconds long.

    A job runs for 0.5-1.5s, or 4-6s for a ``slow_rate`` share. ``dedupe=True`` gives every job an
    idempotency key and the consumer a store that outlives the redelivery window. Draws come from
    one seeded generator in event order, so two runs with the same arguments match exactly.
    """
    draw = _random.Random(seed)
    clock = ManualClock()
    queue = JobQueue(
        visibility_timeout=lease,
        max_deliveries=max_deliveries,
        redelivery=constant(0.0),  # this model never nacks; leases running out is the redelivery
        clock=clock,
    )
    applied: Counter[int] = Counter()

    def handler(job: Job) -> None:
        applied[job.id] += 1

    store = DedupeStore(queue.redelivery_window() + 3600.0, clock=clock) if dedupe else None
    consumer = Consumer(queue, handler, dedupe=store)
    for n in range(jobs):
        queue.enqueue(n, idempotency_key=f"job-{n}" if dedupe else None)

    running: list[tuple[float, int, Lease, bool]] = []  # (finishes_at, tiebreak, lease, crashes)
    idle = workers
    tiebreak = 0
    while True:
        while idle:
            got = consumer.take()
            if got is None:
                break
            slow = draw.random() < slow_rate
            duration = draw.uniform(4.0, 6.0) if slow else draw.uniform(0.5, 1.5)
            crashes = draw.random() < crash_rate
            tiebreak += 1
            heapq.heappush(running, (clock() + duration, tiebreak, got, crashes))
            idle -= 1
        if not running and not len(queue):
            break
        due = [t for t in (queue.next_visible_at(),) if t is not None and t > clock()]
        if running:
            due.append(running[0][0])
        clock.set(min(due))
        while running and running[0][0] <= clock():
            _, _, done, crashes = heapq.heappop(running)
            consumer.apply(done)
            if not crashes:
                queue.ack(done)  # refused when the lease ran out and another worker took the job
            idle += 1
    return FleetRun(
        jobs=jobs,
        deliveries=queue.deliveries,
        effects=sum(applied.values()),
        unapplied=jobs - len(applied),
        dead_letters=len(queue.dead_letters),
        makespan=clock(),
    )
