"""Retry under an outage, per backoff policy. Run: python benchmarks/bench_retry.py

The rows are simulated time (a ManualClock per caller), so they are the same on every machine;
only the last section, the cost of the retry loop itself, is wall time.
"""

from __future__ import annotations

import math
import random
import time
from collections import Counter

from syslab.clock import ManualClock
from syslab.retry import Backoff, RetryPolicy, constant, exponential, full_jitter, retry
from syslab.retry.outage import simulate_outage

CLIENTS = 1000
OUTAGE = 5.0  # seconds the dependency is down, from t=0
POLICIES: list[tuple[str, Backoff]] = [
    ("constant 0.5s", constant(0.5)),
    ("exponential 0.1s x2", exponential(0.1)),
    ("exponential 0.1s x2, cap 1s", exponential(0.1, cap=1.0)),
    ("full jitter 0.1s x2", full_jitter(0.1)),
    ("full jitter 0.1s x2, cap 1s", full_jitter(0.1, cap=1.0)),
]


def outage_rows() -> None:
    print(
        f"{CLIENTS} callers fail together at t=0; the dependency is down for {OUTAGE:.0f}s; "
        "max 12 attempts, no deadline"
    )
    print(
        f"{'policy':<30} {'calls during':>12} {'peak/s during':>13} "
        f"{'peak/100ms after':>16} {'got through':>11} {'last in at':>10}"
    )
    for name, backoff in POLICIES:
        run = simulate_outage(
            RetryPolicy(backoff, max_attempts=12),
            clients=CLIENTS,
            outage_end=OUTAGE,
            random=random.Random(1).random,
        )
        per_second = Counter(math.floor(t) for t in run.calls if 0 < t < OUTAGE)
        peak_during = max(per_second.values(), default=0)
        after = [t for t in run.calls if t >= OUTAGE]
        print(
            f"{name:<30} {run.during():>12} {peak_during:>13} "
            f"{run.peak(0.1, since=OUTAGE):>16} {run.succeeded:>11} "
            f"{max(after, default=float('nan')):>9.2f}s"
        )
    print("peak/s during counts retries only: every policy makes its first 1000 calls at t=0")


def overhead() -> None:
    n = 200_000
    clock = ManualClock()
    policy = RetryPolicy(constant(0.1))
    start = time.perf_counter()
    for _ in range(n):
        retry(lambda: None, policy, clock=clock, sleep=clock.advance)
    elapsed = time.perf_counter() - start
    print(f"\nretry() around a call that succeeds first time: {elapsed / n * 1e9:5.0f} ns/call")


def main() -> None:
    outage_rows()
    overhead()


if __name__ == "__main__":
    main()
