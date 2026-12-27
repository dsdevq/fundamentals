"""Fake I/O for the async part: delays are loop ticks the test counts, never seconds.

One tick is one pass through the event loop (`await asyncio.sleep(0)`), so ordering and counts
come out the same on every machine and nothing in a test depends on wall time.
"""

from __future__ import annotations

import asyncio
import threading


async def ticks(n: int) -> None:
    """Yield to the event loop `n` times: the fake network latency."""
    for _ in range(n):
        await asyncio.sleep(0)


class Overloaded(Exception):
    """The backend is past its capacity and refused the call (a 503)."""


class FakeBackend:
    """A service that serves at most `capacity` calls at once and refuses the rest.

    Each admitted call takes `latency` ticks. `peak` is the most calls it served at once.
    """

    def __init__(self, capacity: int, latency: int = 3) -> None:
        self.capacity = capacity
        self.latency = latency
        self.in_flight = 0
        self.peak = 0
        self.served = 0
        self.rejected = 0

    async def call(self, item: int) -> int:
        self.in_flight += 1
        try:
            if self.in_flight > self.capacity:
                self.rejected += 1
                raise Overloaded(f"{self.in_flight} calls in flight, capacity {self.capacity}")
            self.peak = max(self.peak, self.in_flight)
            await ticks(self.latency)
            self.served += 1
            return item
        finally:
            self.in_flight -= 1


class BlockingDevice:
    """A synchronous read, like `requests.get` or a driver without async support.

    `read` blocks its thread until `released` is set, or for `latency` real seconds at most, the
    cap that keeps the blocked-loop failure from hanging. Tests assert how many loop ticks ran
    meanwhile, never how long it took.
    """

    def __init__(self, latency: float = 0.05) -> None:
        self.latency = latency
        self.released = threading.Event()

    def read(self) -> bytes:
        self.released.wait(self.latency)
        return b"payload"
