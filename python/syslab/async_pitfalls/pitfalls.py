"""Five async mistakes, each with the failing side and the fixed side.

Every function runs its own event loop (`asyncio.run`) and returns what the demo prints and the
tests assert: counts of loop ticks, calls and tasks. The failing side is the code people write;
the fixed side differs by one line.
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import warnings

from syslab.async_pitfalls.fakeio import BlockingDevice, FakeBackend, Overloaded, ticks

HEARTBEATS_BEFORE_RELEASE = 3


def blocked_loop(offload: bool) -> int:
    """Read a blocking device while a heartbeat task ticks. Returns the heartbeats that ran
    during the read: 0 when the read runs on the loop, at least 3 when `asyncio.to_thread` runs it.

    The device is released by the heartbeat itself, so the fixed side only finishes because the
    loop kept running.
    """

    async def main() -> int:
        device = BlockingDevice()
        beats = 0

        async def heartbeat() -> None:
            nonlocal beats
            while True:
                await asyncio.sleep(0)
                beats += 1
                if beats >= HEARTBEATS_BEFORE_RELEASE:
                    device.released.set()

        task = asyncio.create_task(heartbeat())
        if offload:
            await asyncio.to_thread(device.read)
        else:
            device.read()  # blocks the loop thread: the heartbeat cannot run
        during = beats
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return during

    return asyncio.run(main())


async def save(store: list[str], item: str) -> None:
    store.append(item)


def lost_await(awaited: bool) -> tuple[int, list[str]]:
    """Save one item through a coroutine function. Returns how many items were stored and the
    RuntimeWarning texts Python raised: calling `save(...)` without `await` builds a coroutine
    object, discards it, and never runs the body.
    """
    store: list[str] = []

    async def handler() -> None:
        if awaited:
            await save(store, "order-1")
        else:
            save(store, "order-1")  # type: ignore[unused-coroutine]

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")  # pytest turns warnings into errors; capture on purpose
        asyncio.run(handler())
        gc.collect()
    return len(store), [str(w.message) for w in caught if w.category is RuntimeWarning]


def flood(calls: int, capacity: int, bounded: bool) -> FakeBackend:
    """`gather` `calls` requests at a backend that serves `capacity` at once. With
    `bounded`, an `asyncio.Semaphore(capacity)` keeps the rest waiting on the client side.
    Returns the backend: `served`, `rejected` and `peak` say what it saw.
    """

    async def main() -> FakeBackend:
        backend = FakeBackend(capacity)
        gate = asyncio.Semaphore(capacity)

        async def one(i: int) -> int:
            if bounded:
                async with gate:
                    return await backend.call(i)
            return await backend.call(i)

        await asyncio.gather(*(one(i) for i in range(calls)), return_exceptions=True)
        return backend

    return asyncio.run(main())


def timeout_leak(cancel: bool) -> int:
    """Give up on a job after a timeout. Returns how many steps the job took after the caller
    had given up: `asyncio.wait(..., timeout=)` only stops waiting, `asyncio.wait_for` also cancels.
    """

    async def main() -> int:
        steps = 0

        async def job() -> None:
            nonlocal steps
            while True:
                await asyncio.sleep(0)
                steps += 1

        task = asyncio.create_task(job())
        if cancel:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(task, timeout=0.01)
        else:
            await asyncio.wait({task}, timeout=0.01)
        at_timeout = steps
        await ticks(5)
        after = steps - at_timeout
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return after

    return asyncio.run(main())


def swallowed_cancel(swallow: bool, workers: int = 3) -> tuple[int, list[str]]:
    """Shut down `workers` tasks the way a server shutdown does: cancel each, give them a few
    ticks. Returns how many are still alive and the order their cleanup ran in. A worker that
    catches `CancelledError` and carries on is still looping; one that re-raises is done.
    """

    async def main() -> tuple[int, list[str]]:
        stop = asyncio.Event()
        log: list[str] = []

        async def worker(name: str) -> None:
            while not stop.is_set():
                try:
                    await asyncio.sleep(0)
                except asyncio.CancelledError:
                    log.append(f"{name} cancelled")
                    if not swallow:
                        raise

        tasks = [asyncio.create_task(worker(f"w{i}")) for i in range(workers)]
        await ticks(2)
        for t in tasks:
            t.cancel()
        await ticks(5)
        alive = sum(not t.done() for t in tasks)
        stop.set()  # let a swallowing worker end so the run closes cleanly
        await asyncio.gather(*tasks, return_exceptions=True)
        return alive, log

    return asyncio.run(main())


__all__ = [
    "Overloaded",
    "blocked_loop",
    "flood",
    "lost_await",
    "save",
    "swallowed_cancel",
    "timeout_leak",
]
