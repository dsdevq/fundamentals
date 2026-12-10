"""Flip a failure switch on the idempotent job queue and watch what happens.

Each switch runs the failing side, then the fixed side, one line each.

python demos/jobqueue_demo.py --switch crash-before-ack
python demos/jobqueue_demo.py --switch short-lease
python demos/jobqueue_demo.py --switch short-retention
python demos/jobqueue_demo.py --switch poison
python demos/jobqueue_demo.py --switch out-of-order
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence

from syslab.clock import ManualClock
from syslab.jobqueue import Consumer, DedupeStore, Job, JobQueue


def crash_before_ack() -> tuple[int, int]:
    """A worker charges the card, then crashes before it acks; the lease runs out and another
    worker gets the job. Returns the charges (no idempotency key, one key per payment)."""

    def charges(name: str, key: str | None) -> int:
        clock = ManualClock()
        queue = JobQueue(visibility_timeout=30, clock=clock)
        ledger: list[object] = []
        consumer = Consumer(
            queue, lambda job: ledger.append(job.payload), dedupe=DedupeStore(3600, clock=clock)
        )
        queue.enqueue(100, idempotency_key=key)
        lease = consumer.take()
        assert lease is not None
        consumer.apply(lease)  # the charge lands; the worker dies before queue.ack(lease)
        clock.advance(30)  # the lease runs out; the job is visible again
        result = consumer.step()
        redelivery = result.value if result is not None else "not delivered"
        print(f"{name:<31} -> card charged {len(ledger)} time(s); the redelivery: {redelivery}")
        return len(ledger)

    return charges("no idempotency key", None), charges("one idempotency key per payment", "pay-1")


def short_lease(job_takes: float = 3.0) -> tuple[int, int]:
    """A job takes 3s; a second worker polls at t=2. Returns how many workers run the job at once
    (a 1s lease, a 10s lease)."""

    def holders(name: str, lease: float) -> int:
        clock = ManualClock()
        queue = JobQueue(visibility_timeout=lease, clock=clock)
        queue.enqueue("resize image")
        first = queue.take()
        clock.advance(2.0)  # the first worker is still at it
        second = queue.take()
        running = sum(got is not None for got in (first, second))
        clock.advance(job_takes - 2.0)
        acked = first is not None and queue.ack(first)
        print(
            f"{name:<10} job takes {job_takes:.0f}s: {running} worker(s) run it at once; "
            f"the first worker's ack is {'accepted' if acked else 'refused'}"
        )
        return running

    return holders("1s lease", 1.0), holders("10s lease", 10.0)


def short_retention() -> tuple[int, int]:
    """30s leases, max 3 deliveries; a worker sends the email and crashes before acking. Returns
    the emails sent (dedupe retention 10s, retention longer than the redelivery window)."""

    def emails(name: str, retention: float) -> int:
        clock = ManualClock()
        queue = JobQueue(visibility_timeout=30, max_deliveries=3, clock=clock)
        sent: list[object] = []
        store = DedupeStore(retention, clock=clock)
        consumer = Consumer(queue, lambda job: sent.append(job.payload), dedupe=store)
        queue.enqueue("welcome email", idempotency_key="welcome-u1")
        lease = consumer.take()
        assert lease is not None
        consumer.apply(lease)  # the email goes out; the worker dies before acking
        clock.advance(30)
        consumer.step()
        print(
            f"{name:<26} redelivery window {queue.redelivery_window():.0f}s: "
            f"email sent {len(sent)} time(s)"
        )
        return len(sent)

    window = JobQueue(visibility_timeout=30, max_deliveries=3).redelivery_window()
    return emails("retention 10s", 10.0), emails(f"retention {window + 60:.0f}s", window + 60)


def poison(horizon: float = 3600.0) -> tuple[int, int]:
    """A job whose handler always raises. Returns its deliveries in the first hour (no
    max-delivery count, max 5 deliveries)."""

    def deliveries(name: str, max_deliveries: int | None) -> int:
        clock = ManualClock()
        queue = JobQueue(visibility_timeout=30, max_deliveries=max_deliveries, clock=clock)

        def handler(job: Job) -> None:
            raise ValueError(f"cannot parse {job.payload!r}")

        consumer = Consumer(queue, handler)
        queue.enqueue("{not json")
        while clock() < horizon:
            if consumer.step() is None:
                due = queue.next_visible_at()
                if due is None:
                    break
                clock.set(due)
        print(
            f"{name:<24} after {horizon / 3600:.0f}h: {queue.deliveries} deliveries, "
            f"{len(queue)} still queued, {len(queue.dead_letters)} dead-lettered"
        )
        return queue.deliveries

    return deliveries("no max-delivery count", None), deliveries("max 5 deliveries", 5)


def out_of_order() -> tuple[tuple[object, ...], tuple[object, ...]]:
    """Three updates to one account; the first fails once and is retried after a 1s backoff.
    Returns the order they were applied in (plain queue, ordered by account)."""

    def applied(name: str, ordered: bool) -> tuple[object, ...]:
        clock = ManualClock()
        queue = JobQueue(visibility_timeout=30, ordered=ordered, clock=clock)
        order: list[object] = []
        failed_once: set[int] = set()

        def handler(job: Job) -> None:
            if job.payload == 1 and 1 not in failed_once:
                failed_once.add(1)
                raise ConnectionError("database blip")
            order.append(job.payload)

        consumer = Consumer(queue, handler)
        for update in (1, 2, 3):
            queue.enqueue(update, ordering_key="acct-1")
        while len(queue):
            if consumer.step() is None:
                clock.advance(1.0)  # nothing visible yet: wait for the retry's backoff
        print(f"{name:<22} -> updates applied in order {order}")
        return tuple(order)

    return applied("plain queue", False), applied("ordered by account", True)


SWITCHES: dict[str, Callable[[], tuple[object, object]]] = {
    "crash-before-ack": crash_before_ack,
    "short-lease": short_lease,
    "short-retention": short_retention,
    "poison": poison,
    "out-of-order": out_of_order,
}


def main(argv: Sequence[str] | None = None) -> tuple[object, object]:
    """Run one switch; return (failing side, fixed side) so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--switch", required=True, choices=list(SWITCHES))
    a = ap.parse_args(argv)
    return SWITCHES[a.switch]()


if __name__ == "__main__":
    main()
