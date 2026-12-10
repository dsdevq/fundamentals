"""The job queue against lease length. Run: python benchmarks/bench_jobqueue.py

The rows are simulated time (one ManualClock jumping from event to event), so they are the same on
every machine; only the last section, the cost of one enqueue, take and ack, is wall time.
"""

from __future__ import annotations

import time

from syslab.clock import ManualClock
from syslab.jobqueue import JobQueue
from syslab.jobqueue.fleet import run_fleet

JOBS = 2000
WORKERS = 20
LEASES = [0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 120.0]


def lease_rows() -> None:
    print(
        f"{JOBS} jobs, {WORKERS} workers; a job runs 0.5-1.5s, 5% run 4-6s; 2% of workers crash "
        "after the effect, before the ack; max 5 deliveries"
    )
    print(
        f"{'lease':>7} {'deliveries':>10} {'dup effects':>11} {'dup w/ key':>10} "
        f"{'dead letters':>12} {'makespan':>9} {'jobs/s':>7}"
    )
    for lease in LEASES:
        plain = run_fleet(lease=lease, jobs=JOBS, workers=WORKERS, dedupe=False)
        keyed = run_fleet(lease=lease, jobs=JOBS, workers=WORKERS, dedupe=True)
        print(
            f"{lease:>6g}s {plain.deliveries:>10} {plain.duplicates:>11} {keyed.duplicates:>10} "
            f"{plain.dead_letters:>12} {plain.makespan:>8.1f}s {plain.throughput:>7.1f}"
        )
    print(
        "dup effects: handler runs past one per job, no idempotency key. dup w/ key: the same run "
        "with keys and a dedupe store.\ndead letters: jobs that ran out of deliveries, most of "
        "them while a worker was still running them (their effect still lands)."
    )


def overhead() -> None:
    n = 100_000
    queue = JobQueue(visibility_timeout=30, clock=ManualClock())
    start = time.perf_counter()
    for i in range(n):
        queue.enqueue(i)
        lease = queue.take()
        assert lease is not None
        queue.ack(lease)
    elapsed = time.perf_counter() - start
    print(f"\nenqueue + take + ack on an empty queue: {elapsed / n * 1e9:5.0f} ns/job")


def main() -> None:
    lease_rows()
    overhead()


if __name__ == "__main__":
    main()
