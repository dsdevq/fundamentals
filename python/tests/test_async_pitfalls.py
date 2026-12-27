"""The async part: each failure switch loses where its fixed side wins.

Fake I/O counts loop ticks, calls and tasks; nothing here asserts wall time. Source of the
intent: the failure switches the lab's async part promises for learning goals B0 and B2.
"""

import asyncio
import warnings

from syslab.async_pitfalls import (
    FakeBackend,
    blocked_loop,
    flood,
    lost_await,
    swallowed_cancel,
    ticks,
    timeout_leak,
)
from syslab.async_pitfalls.cpu import burn, run_processes, run_sequential, run_threads


def test_a_blocking_call_on_the_loop_stops_every_other_task_until_it_returns() -> None:
    assert blocked_loop(offload=False) == 0


def test_to_thread_lets_other_tasks_run_while_the_blocking_call_waits() -> None:
    assert blocked_loop(offload=True) >= 3  # the heartbeat itself releases the device after 3


def test_a_coroutine_called_without_await_never_runs_and_python_warns() -> None:
    stored, warned = lost_await(awaited=False)
    assert stored == 0
    assert warned == ["coroutine 'save' was never awaited"]


def test_an_awaited_coroutine_runs_and_raises_no_warning() -> None:
    assert lost_await(awaited=True) == (1, [])


def test_gather_without_a_semaphore_floods_a_backend_that_a_bounded_one_protects() -> None:
    flooded = flood(calls=1000, capacity=50, bounded=False)
    protected = flood(calls=1000, capacity=50, bounded=True)
    assert (flooded.served, flooded.rejected) == (50, 950)
    assert (protected.served, protected.rejected, protected.peak) == (1000, 0, 50)


def test_a_semaphore_below_the_capacity_keeps_the_backend_below_it() -> None:
    async def main() -> FakeBackend:
        backend = FakeBackend(capacity=50)
        gate = asyncio.Semaphore(10)

        async def one(i: int) -> int:
            async with gate:
                return await backend.call(i)

        await asyncio.gather(*(one(i) for i in range(100)))
        return backend

    backend = asyncio.run(main())
    assert (backend.peak, backend.served) == (10, 100)


def test_a_timeout_that_does_not_cancel_leaves_the_job_running() -> None:
    assert timeout_leak(cancel=False) >= 4  # 5 ticks given, the job stepped on almost every one


def test_wait_for_cancels_the_job_when_it_times_out() -> None:
    assert timeout_leak(cancel=True) == 0


def test_a_swallowed_cancelled_error_keeps_every_task_alive_past_shutdown() -> None:
    alive, log = swallowed_cancel(swallow=True, workers=3)
    assert alive == 3
    assert log == ["w0 cancelled", "w1 cancelled", "w2 cancelled"]


def test_reraising_cancelled_error_lets_every_task_finish_at_shutdown() -> None:
    alive, log = swallowed_cancel(swallow=False, workers=3)
    assert alive == 0
    assert log == ["w0 cancelled", "w1 cancelled", "w2 cancelled"]


def test_ticks_yield_to_other_tasks_exactly_that_many_times() -> None:
    async def main() -> list[str]:
        order: list[str] = []

        async def named(name: str, n: int) -> None:
            await ticks(n)
            order.append(name)

        await asyncio.gather(named("slow", 3), named("fast", 1))
        return order

    assert asyncio.run(main()) == ["fast", "slow"]


def test_threads_and_processes_compute_what_the_sequential_run_does() -> None:
    # Speed is the benchmark's business (benchmarks/bench_gil.py); this pins that it is comparing
    # the same work.
    expected = [burn(1000)] * 2
    assert run_sequential(2, 1000) == expected
    assert run_threads(2, 1000) == expected
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert run_processes(2, 1000) == expected
