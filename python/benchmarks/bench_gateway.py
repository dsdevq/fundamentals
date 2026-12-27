"""The gateway's queue under load, and its request path. Run: python benchmarks/bench_gateway.py

The first two sections are simulated time (a ManualClock, seeded Poisson arrivals), so they are the
same on every machine; only the last section, the request path itself, is wall time.
"""

from __future__ import annotations

import random
import time

from syslab.cache import LRUCache
from syslab.clock import ManualClock
from syslab.gateway import BatchCost, FakeBackend, Gateway, Request, TenantQuotas, poisson, simulate

DURATION = 120.0
COST = BatchCost(setup=0.5, per_item=0.02)


def batch_rows() -> None:
    print(
        f"batch size vs latency: Poisson arrivals for {DURATION:.0f}s, a batch waits at most 1s, "
        f"batch of n takes {COST.setup}s + {COST.per_item}s x n, queue unbounded"
    )
    print(
        f"{'rate/s':>6} {'max batch':>9} {'served/s':>9} {'p50':>7} {'p99':>7} {'mean batch':>10}"
    )
    for rate in (4, 8, 16):
        arrivals = poisson(rate, DURATION, random.Random(rate))
        for max_batch in (1, 4, 16, 64):
            run = simulate(arrivals, max_batch=max_batch, max_wait=1.0, cost=COST)
            print(
                f"{rate:>6} {max_batch:>9} {run.throughput:>9.1f} "
                f"{run.percentile(50):>6.1f}s {run.percentile(99):>6.1f}s "
                f"{sum(run.batches) / len(run.batches):>10.1f}"
            )


def shedding_rows() -> None:
    print(
        "\nload shedding: 16 requests/s for 120s into a server that does about 12/s "
        "(batches of 8, wait 0.2s)"
    )
    print(f"{'queue bound':>11} {'served':>7} {'shed':>5} {'p50':>7} {'p99':>7} {'drained at':>10}")
    for bound in (None, 64, 16, 8):
        run = simulate(
            poisson(16, DURATION, random.Random(16)),
            max_batch=8,
            max_wait=0.2,
            max_queue=bound,
            cost=COST,
        )
        print(
            f"{bound if bound is not None else 'none':>11} {len(run.latencies):>7} {run.shed:>5} "
            f"{run.percentile(50):>6.1f}s {run.percentile(99):>6.1f}s {run.finished_at:>9.0f}s"
        )


def request_path() -> None:
    n = 50_000
    clock = ManualClock()
    backend = FakeBackend("b", clock, latency=0)
    quotas = TenantQuotas(1e12, 1e12, clock)
    for label, hit in (("cache hit", True), ("cache miss, one backend", False)):
        gateway = Gateway([backend], clock=clock, quotas=quotas, cache=LRUCache(1000, clock=clock))
        if hit:
            gateway.handle(Request("t", "hello"))
        start = time.perf_counter()
        for i in range(n):
            gateway.handle(Request("t", "hello" if hit else f"hello {i}"))
        elapsed = time.perf_counter() - start
        print(f"gateway.handle, {label:<24} {elapsed / n * 1e6:6.1f} us/request")


def main() -> None:
    batch_rows()
    shedding_rows()
    print()
    request_path()


if __name__ == "__main__":
    main()
