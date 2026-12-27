"""CPU-bound work on threads and on processes, for benchmarks/bench_gil.py."""

from __future__ import annotations

import multiprocessing
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor


def burn(n: int) -> int:
    """Pure-Python arithmetic that never releases the GIL."""
    total = 0
    for i in range(n):
        total += i * i % 7
    return total


def run_sequential(jobs: int, n: int) -> list[int]:
    return [burn(n) for _ in range(jobs)]


def run_threads(jobs: int, n: int) -> list[int]:
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(burn, [n] * jobs))


def run_processes(jobs: int, n: int) -> list[int]:
    # spawn, not fork: forking a process that has threads is deprecated since Python 3.12.
    with ProcessPoolExecutor(
        max_workers=jobs, mp_context=multiprocessing.get_context("spawn")
    ) as p:
        return list(p.map(burn, [n] * jobs))


def gil_enabled() -> bool:
    """False only on a free-threaded build (3.13t and later) running with the GIL off."""
    return bool(getattr(sys, "_is_gil_enabled", lambda: True)())
