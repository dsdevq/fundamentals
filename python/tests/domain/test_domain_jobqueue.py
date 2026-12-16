"""Owner-blessed cases 32-40: idempotent job queue (fundamentals#7, exercise 5).

Each docstring is the blessed line, and the expected values are typed from it.
Agents do not edit this folder.
"""

import pytest

from syslab.clock import ManualClock
from syslab.jobqueue import Consumer, DedupeStore, Job, JobQueue


@pytest.mark.parametrize(("key", "charges"), [(None, 2), ("order-1", 1)], ids=["no-key", "key"])
def test_case_32_a_crash_before_the_ack_repeats_the_effect(key: str | None, charges: int) -> None:
    """Why can't a queue give you exactly-once? 30s lease: a worker charges the card and crashes
    before it acks, another takes the job at t=30 → 2 charges without an idempotency key, 1 with
    one. [Crash between effect and ack]"""
    clock = ManualClock()
    queue = JobQueue(visibility_timeout=30, clock=clock)
    charged: list[Job] = []
    consumer = Consumer(queue, charged.append, dedupe=DedupeStore(3600, clock=clock))
    queue.enqueue("charge", idempotency_key=key)

    first = consumer.take()
    assert first is not None
    consumer.apply(first)

    clock.set(30)
    second = consumer.take()
    assert second is not None
    consumer.process(second)

    assert len(charged) == charges


def test_case_33_a_slow_worker_loses_its_job_to_a_second_one() -> None:
    """How does a queue tell a slow worker from a dead one? It can't. 1s lease, a 3s job: worker B
    polls at t=2 → B gets the same job as delivery 2, and worker A's ack at t=3 is refused.
    [Lease shorter than the job]"""
    clock = ManualClock()
    queue = JobQueue(visibility_timeout=1, clock=clock)
    job = queue.enqueue("report")
    worker_a = queue.take()
    assert worker_a is not None

    clock.set(2)
    worker_b = queue.take()
    assert worker_b is not None
    assert worker_b.job == job
    assert worker_b.delivery == 2

    clock.set(3)
    assert queue.ack(worker_a) is False


@pytest.mark.parametrize(("retention", "runs"), [(10, 2), (120, 1)], ids=["10s", "120s"])
def test_case_34_a_dedupe_key_must_outlive_the_redelivery(retention: float, runs: int) -> None:
    """How long must you keep a dedupe key? 30s lease, effect done at t=0, no ack, redelivered at
    t=30: with 10s retention → the effect runs twice; with 120s → once.
    [Dedupe retention shorter than the redelivery window]"""
    clock = ManualClock()
    queue = JobQueue(visibility_timeout=30, clock=clock)
    effects: list[Job] = []
    consumer = Consumer(queue, effects.append, dedupe=DedupeStore(retention, clock=clock))
    queue.enqueue("email", idempotency_key="welcome-1")

    first = consumer.take()
    assert first is not None
    consumer.apply(first)

    clock.set(30)
    second = consumer.take()
    assert second is not None
    consumer.process(second)

    assert len(effects) == runs


def test_case_35_a_poison_job_is_dead_lettered_after_max_deliveries() -> None:
    """What happens to a job that fails every time? Handler always raises, max 3 deliveries, each
    retry taken as soon as it is visible → exactly 3 runs, then the job is in the dead-letter list
    and the queue is empty. [Poison job]"""
    clock = ManualClock()
    queue = JobQueue(visibility_timeout=30, max_deliveries=3, clock=clock)
    runs = 0

    def handler(job: Job) -> None:
        nonlocal runs
        runs += 1
        raise ValueError("bad payload")

    consumer = Consumer(queue, handler)
    job = queue.enqueue("poison")

    # Bounded, so a queue that never dead-letters fails the test instead of hanging it.
    for _ in range(10):
        visible_at = queue.next_visible_at()
        if visible_at is None:
            break
        clock.set(max(clock(), visible_at))
        consumer.step()

    assert runs == 3
    assert [letter.job for letter in queue.dead_letters] == [job]
    assert len(queue) == 0


@pytest.mark.parametrize(
    ("ordered", "order"),
    [(False, ["close", "open"]), (True, ["open", "close"])],
    ids=["plain", "ordered"],
)
def test_case_36_a_retried_job_is_overtaken_unless_ordered(ordered: bool, order: list[str]) -> None:
    """How can an account see "close" before "open"? Both queued for one account, "open" fails once
    and is retried: plain queue → applied close, open; queue ordered by account → applied open,
    close. [Retry overtakes later jobs]"""
    clock = ManualClock()
    queue = JobQueue(visibility_timeout=30, ordered=ordered, clock=clock)
    applied: list[object] = []
    failed_once = False

    def handler(job: Job) -> None:
        nonlocal failed_once
        if job.payload == "open" and not failed_once:
            failed_once = True
            raise ConnectionError("ledger down")
        applied.append(job.payload)

    consumer = Consumer(queue, handler)
    queue.enqueue("open", ordering_key="account-1")
    queue.enqueue("close", ordering_key="account-1")

    for _ in range(10):
        if not len(queue):
            break
        if consumer.step() is None:
            clock.advance(1)

    assert applied == order


def test_case_37_a_failing_job_blocks_its_own_key_only() -> None:
    """What does per-key ordering cost? Ordered queue, account A's first job is waiting out its
    retry backoff → A's second job is not delivered, account B's job is.
    [Ordering: head-of-line blocking]
    """
    queue = JobQueue(visibility_timeout=30, ordered=True, clock=ManualClock())
    queue.enqueue("a1", ordering_key="A")
    queue.enqueue("a2", ordering_key="A")
    queue.enqueue("b1", ordering_key="B")
    first = queue.take()
    assert first is not None
    assert first.job.payload == "a1"
    assert queue.nack(first)

    delivered = []
    while (lease := queue.take()) is not None:
        delivered.append(lease.job.payload)

    assert delivered == ["b1"]


class WorkerDied(BaseException):
    """Not an ``Exception``: a dead process runs no error handling, so it must not nack."""


def test_case_38_dying_between_effect_and_record_charges_twice_despite_the_key() -> None:
    """Why must the dedupe record commit in the same transaction as the effect? The handler charges
    the card, then dies before the key is recorded → the redelivery charges again, 2 charges despite
    the key. [Dedupe check and effect not atomic]"""
    clock = ManualClock()
    queue = JobQueue(visibility_timeout=30, clock=clock)
    charged: list[Job] = []

    def handler(job: Job) -> None:
        charged.append(job)
        if len(charged) == 1:
            raise WorkerDied

    consumer = Consumer(queue, handler, dedupe=DedupeStore(3600, clock=clock))
    queue.enqueue("charge", idempotency_key="order-1")

    with pytest.raises(WorkerDied):
        consumer.step()

    clock.set(30)
    consumer.step()

    assert len(charged) == 2


def test_case_39_a_healthy_slow_job_can_be_dead_lettered() -> None:
    """Can a healthy job end up in the dead-letter list? 1s lease, max 2 deliveries, a job that
    takes 5s: taken at t=0 and t=1, both workers still running → the take at t=2 gets nothing and
    the job is dead-lettered with 2 deliveries. [Dead-lettering a job that is still running]"""
    clock = ManualClock()
    queue = JobQueue(visibility_timeout=1, max_deliveries=2, clock=clock)
    job = queue.enqueue("export")
    assert queue.take() is not None
    clock.set(1)
    assert queue.take() is not None

    clock.set(2)

    assert queue.take() is None
    assert [(letter.job, letter.deliveries) for letter in queue.dead_letters] == [(job, 2)]


def test_case_40_redeliveries_back_off() -> None:
    """Why back off before a redelivery? Default backoff: nack delivery 1 at t=0 → no delivery at
    t=0.5, delivery 2 at t=1; nack that at t=1 → no delivery at t=2.5, delivery 3 at t=3.
    [Redelivery backoff]"""
    clock = ManualClock()
    queue = JobQueue(visibility_timeout=30, clock=clock)
    queue.enqueue("sync")
    first = queue.take()
    assert first is not None
    assert queue.nack(first)

    clock.set(0.5)
    assert queue.take() is None
    clock.set(1)
    second = queue.take()
    assert second is not None
    assert second.delivery == 2
    assert queue.nack(second)

    clock.set(2.5)
    assert queue.take() is None
    clock.set(3)
    third = queue.take()
    assert third is not None
    assert third.delivery == 3
