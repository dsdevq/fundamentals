import math
from collections.abc import Callable

import pytest

from syslab.clock import ManualClock
from syslab.jobqueue import Consumer, DedupeStore, Job, JobQueue, Result
from syslab.jobqueue.fleet import run_fleet
from syslab.jobqueue.queue import DEFAULT_REDELIVERY
from syslab.retry import Backoff, constant, exponential, full_jitter


def queue(
    clock: ManualClock,
    *,
    visibility_timeout: float = 30.0,
    max_deliveries: int | None = 5,
    redelivery: Backoff = DEFAULT_REDELIVERY,
    ordered: bool = False,
    random: Callable[[], float] = lambda: 0.5,
) -> JobQueue:
    return JobQueue(
        visibility_timeout=visibility_timeout,
        max_deliveries=max_deliveries,
        redelivery=redelivery,
        ordered=ordered,
        clock=clock,
        random=random,
    )


# Delivery: lease, ack, expiry


def test_take_leases_the_oldest_job_and_hides_it_from_other_workers() -> None:
    clock = ManualClock()
    q = queue(clock)
    first = q.enqueue("a")
    q.enqueue("b")
    lease = q.take()
    assert lease is not None and lease.job == first and lease.delivery == 1
    assert lease.expires_at == 30.0
    other = q.take()
    assert other is not None and other.job.payload == "b"
    assert q.take() is None


def test_ack_removes_the_job_for_good() -> None:
    clock = ManualClock()
    q = queue(clock)
    q.enqueue("a")
    lease = q.take()
    assert lease is not None and q.ack(lease)
    assert len(q) == 0
    clock.advance(3600)
    assert q.take() is None
    assert not q.ack(lease)  # a second ack of the same lease finds nothing


def test_an_expired_lease_makes_the_job_visible_again_at_the_boundary() -> None:
    clock = ManualClock()
    q = queue(clock)
    q.enqueue("a")
    assert q.take() is not None
    clock.set(29.999)
    assert q.take() is None  # still leased just before the timeout
    clock.set(30.0)
    again = q.take()
    assert again is not None and again.delivery == 2  # at least once: the same job, delivered again


def test_ack_from_a_worker_that_lost_its_lease_is_refused() -> None:
    clock = ManualClock()
    q = queue(clock)
    q.enqueue("a")
    old = q.take()
    clock.advance(30)
    new = q.take()
    assert old is not None and new is not None
    assert not q.ack(old) and not q.nack(old)
    assert q.ack(new)


def test_an_expired_lease_nobody_took_over_can_still_ack() -> None:
    clock = ManualClock()
    q = queue(clock)
    q.enqueue("a")
    lease = q.take()
    clock.advance(45)
    assert lease is not None and q.ack(lease)
    assert len(q) == 0


def test_nack_redelivers_after_the_retry_backoff() -> None:
    clock = ManualClock()
    q = queue(clock, redelivery=exponential(1.0), max_deliveries=10)
    q.enqueue("a")
    visible_again = []
    for _ in range(4):
        lease = q.take()
        assert lease is not None and q.nack(lease)
        due = q.next_visible_at()
        assert due is not None
        visible_again.append(due - clock())
        clock.set(due)
    assert visible_again == [1.0, 2.0, 4.0, 8.0]


def test_nack_jitter_draws_from_the_random_it_is_given() -> None:
    clock = ManualClock()
    q = queue(clock, redelivery=full_jitter(4.0), random=lambda: 0.25)
    q.enqueue("a")
    lease = q.take()
    assert lease is not None and q.nack(lease)
    assert q.next_visible_at() == 1.0


def test_the_last_allowed_delivery_goes_to_the_dead_letter_list() -> None:
    clock = ManualClock()
    q = queue(clock, max_deliveries=2, redelivery=constant(0.0))
    job = q.enqueue("a")
    first = q.take()
    assert first is not None and q.nack(first)
    second = q.take()
    assert second is not None and second.delivery == 2 and q.nack(second)
    assert len(q) == 0 and q.take() is None
    assert [(d.job, d.deliveries) for d in q.dead_letters] == [(job, 2)]


def test_a_job_whose_last_lease_expired_is_dead_lettered_not_delivered() -> None:
    clock = ManualClock()
    q = queue(clock, max_deliveries=1)
    q.enqueue("a")
    q.enqueue("b")
    assert q.take() is not None  # "a": its only delivery
    assert q.take() is not None  # "b"
    clock.advance(30)
    assert q.take() is None  # both leases ran out, both deliveries used up
    assert [d.job.payload for d in q.dead_letters] == ["a", "b"]


def test_redelivery_window_sums_leases_plus_longest_backoff() -> None:
    q = JobQueue(visibility_timeout=30, max_deliveries=3, redelivery=exponential(1.0))
    assert q.redelivery_window() == (30 + 1) + (30 + 2)
    jittered = JobQueue(visibility_timeout=30, max_deliveries=2, redelivery=full_jitter(10.0))
    assert jittered.redelivery_window() == 40  # the jitter's ceiling, not a draw
    assert JobQueue(visibility_timeout=30, max_deliveries=None).redelivery_window() == math.inf


def test_invalid_queue_rejected() -> None:
    with pytest.raises(ValueError):
        JobQueue(visibility_timeout=0)
    with pytest.raises(ValueError):
        JobQueue(visibility_timeout=1, max_deliveries=0)


# Dedupe store


def test_dedupe_store_remembers_a_key_strictly_before_its_retention() -> None:
    clock = ManualClock()
    store = DedupeStore(10, clock=clock)
    store.record("k")
    clock.set(9.999)
    assert "k" in store
    clock.set(10.0)
    assert "k" not in store


def test_dedupe_store_memory_is_bounded_by_retention_not_by_run_time() -> None:
    clock = ManualClock()
    store = DedupeStore(10, clock=clock)
    for n in range(1000):
        store.record(f"k{n}")
        clock.advance(1)
    assert len(store) == 10


def test_invalid_dedupe_store_rejected() -> None:
    with pytest.raises(ValueError):
        DedupeStore(0)


# Consumer


def test_consumer_applies_then_acks_and_skips_a_key_it_has_seen() -> None:
    clock = ManualClock()
    q = queue(clock)
    log: list[object] = []
    consumer = Consumer(q, lambda job: log.append(job.payload), dedupe=DedupeStore(60, clock=clock))
    q.enqueue("charge", idempotency_key="pay-1")
    q.enqueue("charge again", idempotency_key="pay-1")  # the producer retried its enqueue
    assert consumer.step() is Result.APPLIED
    assert consumer.step() is Result.DUPLICATE
    assert consumer.step() is None
    assert log == ["charge"] and len(q) == 0


def test_a_failing_handler_nacks_and_the_job_comes_back() -> None:
    clock = ManualClock()
    q = queue(clock, redelivery=constant(5.0))
    calls: list[int] = []

    def handler(job: Job) -> None:
        calls.append(job.id)
        if len(calls) == 1:
            raise ConnectionError("database blip")

    consumer = Consumer(q, handler)
    q.enqueue("a")
    assert consumer.step() is Result.FAILED
    assert consumer.step() is None
    clock.advance(5)
    assert consumer.step() is Result.APPLIED
    assert len(calls) == 2 and len(q) == 0


def test_base_exceptions_in_the_handler_are_not_swallowed() -> None:
    def handler(job: Job) -> None:
        raise KeyboardInterrupt

    clock = ManualClock()
    q = queue(clock)
    q.enqueue("a")
    with pytest.raises(KeyboardInterrupt):
        Consumer(q, handler).step()


# Failure switches: each test shows the failing side, then the fixed side.


def test_a_crash_between_effect_and_ack_applies_the_effect_twice_without_a_key() -> None:
    def charges(key: str | None) -> int:
        clock = ManualClock()
        q = queue(clock)
        ledger: list[object] = []
        consumer = Consumer(
            q, lambda job: ledger.append(job.payload), dedupe=DedupeStore(3600, clock=clock)
        )
        q.enqueue(100, idempotency_key=key)
        lease = consumer.take()
        assert lease is not None
        consumer.apply(lease)  # crash: no ack
        clock.advance(30)
        consumer.step()
        assert len(q) == 0
        return len(ledger)

    assert charges(None) == 2
    assert charges("pay-1") == 1


def test_a_lease_shorter_than_the_job_lets_two_workers_run_it_at_once() -> None:
    def holders(lease: float) -> int:
        clock = ManualClock()
        q = queue(clock, visibility_timeout=lease)
        q.enqueue("resize image")
        first = q.take()
        clock.advance(2.0)  # the job takes 3s; a second worker polls at 2s
        second = q.take()
        return sum(got is not None for got in (first, second))

    assert holders(1.0) == 2
    assert holders(10.0) == 1


def test_dedupe_retention_shorter_than_the_redelivery_window_lets_the_duplicate_through() -> None:
    def emails(retention: float) -> int:
        clock = ManualClock()
        q = queue(clock, max_deliveries=3)
        sent: list[object] = []
        consumer = Consumer(
            q, lambda job: sent.append(job.payload), dedupe=DedupeStore(retention, clock=clock)
        )
        q.enqueue("welcome", idempotency_key="welcome-u1")
        lease = consumer.take()
        assert lease is not None
        consumer.apply(lease)  # crash: no ack
        clock.advance(30)
        consumer.step()
        return len(sent)

    window = queue(ManualClock(), max_deliveries=3).redelivery_window()
    assert emails(10.0) == 2
    assert emails(window) == 1


def test_a_poison_job_without_a_max_delivery_count_is_redelivered_forever() -> None:
    def run(max_deliveries: int | None, horizon: float = 3600.0) -> JobQueue:
        clock = ManualClock()
        q = queue(clock, max_deliveries=max_deliveries)

        def handler(job: Job) -> None:
            raise ValueError("cannot parse")

        consumer = Consumer(q, handler)
        q.enqueue("{not json")
        while clock() < horizon:
            if consumer.step() is None:
                due = q.next_visible_at()
                if due is None:
                    break
                clock.set(due)
        return q

    forever = run(None)
    assert forever.deliveries == 65 and len(forever) == 1 and not forever.dead_letters
    bounded = run(5)
    assert bounded.deliveries == 5 and len(bounded) == 0 and len(bounded.dead_letters) == 1


def test_a_retried_job_overtakes_later_ones_unless_the_queue_keeps_per_key_order() -> None:
    def applied(ordered: bool) -> list[object]:
        clock = ManualClock()
        q = queue(clock, ordered=ordered)
        order: list[object] = []
        failed: set[object] = set()

        def handler(job: Job) -> None:
            if job.payload == 1 and not failed:
                failed.add(job.payload)
                raise ConnectionError("database blip")
            order.append(job.payload)

        consumer = Consumer(q, handler)
        for update in (1, 2, 3):
            q.enqueue(update, ordering_key="acct-1")
        q.enqueue("other account", ordering_key="acct-2")
        while len(q):
            if consumer.step() is None:
                clock.advance(1.0)
        return order

    assert applied(False) == [2, 3, "other account", 1]
    assert applied(True) == ["other account", 1, 2, 3]  # only acct-1 waits for its retry


# Fleet model (the benchmark's)


def test_fleet_duplicates_fall_with_lease_length_and_the_key_removes_them() -> None:
    short = run_fleet(lease=1.0, jobs=300, workers=10, dedupe=False)
    long = run_fleet(lease=30.0, jobs=300, workers=10, dedupe=False)
    keyed = run_fleet(lease=1.0, jobs=300, workers=10, dedupe=True)
    assert short.duplicates > long.duplicates > 0  # crashes still duplicate with a long lease
    assert keyed.duplicates == 0
    assert keyed.deliveries == short.deliveries  # same seed, same schedule: only the effects differ


def test_fleet_a_long_lease_stretches_the_run_behind_crashed_jobs() -> None:
    right = run_fleet(lease=10.0, jobs=300, workers=10, dedupe=True)
    long = run_fleet(lease=120.0, jobs=300, workers=10, dedupe=True)
    assert long.makespan > right.makespan
