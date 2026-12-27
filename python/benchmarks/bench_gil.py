"""CPU-bound work: sequential, threads, processes. Run: python benchmarks/bench_gil.py

Wall time, so absolute numbers depend on the machine; compare the rows to each other. On a normal
build threads take about as long as running the jobs one after another (one thread holds the GIL at
a time) while processes use one core each, so they win when the machine has the cores.
A free-threaded build (python3.13t and later, GIL off) lets threads run in parallel too:
the line below says which build this is.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable

from syslab.async_pitfalls.cpu import gil_enabled, run_processes, run_sequential, run_threads

JOBS = 4
N = 3_000_000


def timed(run: Callable[[int, int], list[int]]) -> tuple[float, list[int]]:
    start = time.perf_counter()
    result = run(JOBS, N)
    return time.perf_counter() - start, result


def main() -> None:
    print(
        f"python {sys.version.split()[0]}, GIL {'on' if gil_enabled() else 'off (free-threaded)'}, "
        f"{os.cpu_count()} cpus; {JOBS} jobs of {N:,} iterations"
    )
    base, expected = timed(run_sequential)
    print(f"{'how':<12} {'seconds':>8} {'vs sequential':>14}")
    for name, run in [
        ("sequential", run_sequential),
        ("threads", run_threads),
        ("processes", run_processes),
    ]:
        seconds, result = timed(run)
        assert result == expected, f"{name} computed a different answer"
        print(f"{name:<12} {seconds:>8.2f} {base / seconds:>13.2f}x")


if __name__ == "__main__":
    main()
