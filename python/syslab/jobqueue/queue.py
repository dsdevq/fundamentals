"""An at-least-once job queue: enqueue, lease for a visibility timeout, ack or nack.

A worker ``take``s a job and holds a lease on it for ``visibility_timeout`` seconds; no other worker
sees the job meanwhile. ``ack`` removes it. A lease that runs out (the worker crashed, or is slow)
makes the job visible again, so it is delivered again: at least once, never exactly once. ``nack``
hands it back early and it is redelivered after a backoff from ``syslab.retry``. A job delivered
``max_deliveries`` times without an ack is moved to ``dead_letters`` instead of being delivered
again.

Nothing runs in the background: a lease expires when a ``take`` finds it expired. Time comes from
``clock=`` and jitter from ``random=``, so tests drive every step with a ``ManualClock``.
"""

from __future__ import annotations

import math
import random as _random
from dataclasses import dataclass

from syslab.clock import Clock, monotonic
from syslab.retry import Backoff, exponential
from syslab.retry.backoff import Random

DEFAULT_REDELIVERY = exponential(1.0, cap=60.0)
"""Wait 1s before the first redelivery after a nack, doubling each time up to a minute."""


@dataclass(frozen=True)
class Job:
    """What the producer enqueued. ``id`` is the queue's; the keys are the producer's.

    ``idempotency_key`` names the effect: two jobs, or two deliveries of one job, with the same key
    must apply it once (the consumer's dedupe store enforces that). ``ordering_key`` groups jobs
    whose order matters (one account, one document); it only constrains an ``ordered`` queue.
    """

    id: int
    payload: object
    idempotency_key: str | None = None
    ordering_key: str | None = None


@dataclass(frozen=True)
class Lease:
    """One delivery of a job to one worker, valid until ``expires_at``.

    ``token`` tells deliveries apart: once the job is leased again, an ``ack`` or ``nack`` made
    with this lease is refused (it comes from a worker that lost the job).
    """

    job: Job
    token: int
    delivery: int  # 1 for the first delivery of the job
    expires_at: float


@dataclass(frozen=True)
class DeadLetter:
    """A job that was delivered ``deliveries`` times without an ack, set aside for a human."""

    job: Job
    deliveries: int


@dataclass
class _Entry:
    job: Job
    deliveries: int = 0
    visible_at: float = -math.inf  # leased (or waiting for a redelivery) until then
    token: int | None = None  # the latest lease; None before the first delivery


class JobQueue:
    """In-memory at-least-once queue with leases, redelivery backoff and a dead-letter list.

    ``max_deliveries=None`` means no limit: a job that always fails is delivered forever.
    ``ordered=True`` keeps per-``ordering_key`` order: a job is not delivered while an earlier job
    with the same key is still in the queue, leased or waiting for its redelivery.
    """

    def __init__(
        self,
        *,
        visibility_timeout: float,
        max_deliveries: int | None = 5,
        redelivery: Backoff = DEFAULT_REDELIVERY,
        ordered: bool = False,
        clock: Clock = monotonic,
        random: Random = _random.random,
    ) -> None:
        if visibility_timeout <= 0:
            raise ValueError("visibility_timeout must be > 0")
        if max_deliveries is not None and max_deliveries < 1:
            raise ValueError("max_deliveries must be >= 1, or None for no limit")
        self.visibility_timeout = visibility_timeout
        self.max_deliveries = max_deliveries
        self.redelivery = redelivery
        self.ordered = ordered
        self._clock = clock
        self._random = random
        self._entries: dict[int, _Entry] = {}  # insertion order is enqueue order
        self._next_id = 0
        self._next_token = 0
        self.dead_letters: list[DeadLetter] = []
        self.deliveries = 0  # every delivery ever made, redeliveries included

    def __len__(self) -> int:
        """Jobs still in the queue: waiting, leased or waiting for a redelivery."""
        return len(self._entries)

    def enqueue(
        self,
        payload: object,
        *,
        idempotency_key: str | None = None,
        ordering_key: str | None = None,
    ) -> Job:
        self._next_id += 1
        job = Job(self._next_id, payload, idempotency_key, ordering_key)
        self._entries[job.id] = _Entry(job)
        return job

    def take(self) -> Lease | None:
        """Lease the oldest visible job, or return ``None`` when none is visible.

        A visible job that has used up ``max_deliveries`` goes to ``dead_letters`` instead.
        """
        now = self._clock()
        blocked: set[str] = set()  # ordering keys with an earlier job still in the queue
        for entry in list(self._entries.values()):
            key = entry.job.ordering_key
            if self.ordered and key is not None:
                if key in blocked:
                    continue
                blocked.add(key)
            if now < entry.visible_at:
                continue
            if self.max_deliveries is not None and entry.deliveries >= self.max_deliveries:
                self._dead_letter(entry)
                if key is not None:
                    blocked.discard(key)  # gone, so it no longer holds back its key's next job
                continue
            return self._lease(entry, now)
        return None

    def ack(self, lease: Lease) -> bool:
        """Remove the job. Refused (``False``) when the job has been leased again since, or is
        gone: the worker that holds this lease lost the job, and its effect may run twice.

        An expired lease that nobody has taken over is still accepted: the job is done.
        """
        entry = self._current(lease)
        if entry is None:
            return False
        del self._entries[lease.job.id]
        return True

    def nack(self, lease: Lease) -> bool:
        """Hand the job back: it is redelivered after the backoff for this delivery, or goes to
        ``dead_letters`` if this was its last allowed delivery. Refused like ``ack``.
        """
        entry = self._current(lease)
        if entry is None:
            return False
        if self.max_deliveries is not None and entry.deliveries >= self.max_deliveries:
            self._dead_letter(entry)
        else:
            entry.visible_at = self._clock() + self.redelivery.delay(entry.deliveries, self._random)
        return True

    def next_visible_at(self) -> float | None:
        """When the next job becomes visible (now, if one already is); ``None`` when empty.

        Ignores ``ordered``: a job blocked behind its key's earlier job may still be invisible then.
        """
        return min((e.visible_at for e in self._entries.values()), default=None)

    def redelivery_window(self) -> float:
        """Time from a job's first delivery to the start of its last one, when a worker takes it
        the moment it becomes visible: a whole lease plus the longest backoff per redelivery.

        Not a guaranteed bound: queue backlog, and a late ``nack`` on an expired lease nobody took
        over, add to it. It is the minimum retention for a dedupe store; shorter can forget a key
        while a duplicate is still on its way, and real retention needs headroom beyond it.
        ``inf`` without ``max_deliveries``.
        """
        if self.max_deliveries is None:
            return math.inf
        longest = 1.0  # a jittered delay is drawn from [0, ceiling), so 1.0 gives the ceiling
        return sum(
            self.visibility_timeout + self.redelivery.delay(n, lambda: longest)
            for n in range(1, self.max_deliveries)
        )

    def _lease(self, entry: _Entry, now: float) -> Lease:
        self._next_token += 1
        entry.token = self._next_token
        entry.deliveries += 1
        entry.visible_at = now + self.visibility_timeout
        self.deliveries += 1
        return Lease(entry.job, entry.token, entry.deliveries, entry.visible_at)

    def _current(self, lease: Lease) -> _Entry | None:
        entry = self._entries.get(lease.job.id)
        if entry is None or entry.token != lease.token:
            return None
        return entry

    def _dead_letter(self, entry: _Entry) -> None:
        del self._entries[entry.job.id]
        self.dead_letters.append(DeadLetter(entry.job, entry.deliveries))
