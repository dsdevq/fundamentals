"""The consumer side: a dedupe store of processed idempotency keys, and a worker that uses it.

The queue delivers at least once, so the consumer must make a second delivery harmless. It records
each job's idempotency key once the effect has run, and skips the effect when a later delivery
carries a key it still remembers. It remembers a key for ``retention`` seconds only: a duplicate
that arrives after that is applied again.
"""

from __future__ import annotations

import enum
from collections.abc import Callable

from syslab.clock import Clock, monotonic
from syslab.jobqueue.queue import Job, JobQueue, Lease


class DedupeStore:
    """Idempotency keys processed in the last ``retention`` seconds.

    A key recorded at ``t`` is remembered strictly before ``t + retention``. Every key is kept the
    same time, so the oldest is always first: ``record`` drops expired keys from the front, and the
    store holds about ``retention`` seconds' worth of keys, however long it runs.
    """

    def __init__(self, retention: float, *, clock: Clock = monotonic) -> None:
        if retention <= 0:
            raise ValueError("retention must be > 0")
        self.retention = retention
        self._clock = clock
        self._recorded: dict[str, float] = {}  # key -> when, oldest first

    def __len__(self) -> int:
        return len(self._recorded)

    def __contains__(self, key: str) -> bool:
        recorded = self._recorded.get(key)
        return recorded is not None and self._clock() < recorded + self.retention

    def record(self, key: str) -> None:
        now = self._clock()
        self._recorded.pop(key, None)  # re-recording moves the key to the back
        self._recorded[key] = now
        self.purge()

    def purge(self) -> int:
        """Drop the keys past their retention; return how many."""
        now = self._clock()
        dropped = 0
        for key, recorded in list(self._recorded.items()):
            if now < recorded + self.retention:
                break
            del self._recorded[key]
            dropped += 1
        return dropped


class Result(enum.Enum):
    """What ``Consumer.process`` did with one delivery."""

    APPLIED = "applied"  # the effect ran
    DUPLICATE = "duplicate"  # the dedupe store knew the key: acked without running the effect
    FAILED = "failed"  # the handler raised: nacked, so the queue redelivers it later


class Consumer:
    """Runs ``handler`` on each delivered job: the side effect (a charge, an email, a write).

    With a ``dedupe`` store, a job whose idempotency key was processed within the store's retention
    is acked without running the handler. A job without a key cannot be deduplicated.

    Steps are separate so a test or a demo can stop between them: ``take`` a lease, ``apply`` the
    effect, then ``queue.ack``. A worker that crashes after ``apply`` never acks, and the lease
    runs out. ``process`` is the three in a row for a worker that does not crash.
    """

    def __init__(
        self,
        queue: JobQueue,
        handler: Callable[[Job], None],
        *,
        dedupe: DedupeStore | None = None,
    ) -> None:
        self.queue = queue
        self.handler = handler
        self.dedupe = dedupe

    def take(self) -> Lease | None:
        return self.queue.take()

    def apply(self, lease: Lease) -> bool:
        """Run the handler unless the job's key is in the dedupe store; return whether it ran.

        The key is recorded after the handler returns. In a real system the effect and the key go
        in one transaction; here nothing can fail between them. A handler error propagates.
        """
        key = lease.job.idempotency_key
        if self.dedupe is not None and key is not None and key in self.dedupe:
            return False
        self.handler(lease.job)
        if self.dedupe is not None and key is not None:
            self.dedupe.record(key)
        return True

    def process(self, lease: Lease) -> Result:
        """Apply, then ack; nack when the handler raises."""
        try:
            ran = self.apply(lease)
        except Exception:  # any handler error: the queue retries it, max_deliveries bounds that
            self.queue.nack(lease)
            return Result.FAILED
        self.queue.ack(lease)
        return Result.APPLIED if ran else Result.DUPLICATE

    def step(self) -> Result | None:
        """Take one job and process it; ``None`` when no job is visible."""
        lease = self.take()
        return None if lease is None else self.process(lease)
