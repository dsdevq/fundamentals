# Idempotent job queue

`JobQueue` in [`queue.py`](queue.py) delivers jobs at least once; `Consumer` and `DedupeStore` in
[`consumer.py`](consumer.py) make a second delivery harmless. [`fleet.py`](fleet.py) is the load
model the benchmark runs: many workers draining one queue in simulated time.

## How it works

- At-least-once delivery. `enqueue` adds a job; `take` leases the oldest visible one to a worker
  for `visibility_timeout` seconds, and no other worker sees it meanwhile. `ack` removes it. A lease
  that runs out (the worker crashed, or is slower than its lease) makes the job visible again at
  that instant, so it is delivered again. Nothing runs in the background: a `take` finds the expired
  lease.
- Each delivery is a `Lease` with a `token`. Once the job is leased again, an `ack` or `nack` with
  the old lease is refused (`False`): that worker lost the job, and whatever it did may happen twice.
  An expired lease that nobody has taken over can still ack.
- `nack` hands the job back early (the handler failed). It is redelivered after
  `redelivery.delay(delivery)`, a `Backoff` from [`syslab.retry`](../retry/README.md) (default
  exponential from 1s, capped at 60s); jitter draws from the `random=` passed in. A crash has no
  nack: the lease running out is its redelivery delay.
- `max_deliveries` (default 5) bounds the deliveries of one job. A job that has used them up goes
  to `dead_letters` instead of being delivered again: at its last `nack`, or at the first `take`
  after its last lease runs out. `None` means no limit.
- Idempotency. A job carries an optional `idempotency_key` naming its effect. The `Consumer` runs the
  handler, records the key in its `DedupeStore`, then acks; a later delivery whose key the store
  still holds is acked without running the handler (`Result.DUPLICATE`). A job without a key cannot
  be deduplicated.
- The store keeps a key for `retention` seconds (alive strictly before `recorded + retention`) and
  drops expired keys from the front on each `record`, so its size is the keys of the last
  `retention` seconds however long it runs. `queue.redelivery_window()` is how long a duplicate
  takes to arrive when a worker is free the moment it becomes visible: for each redelivery a whole
  lease plus the longest backoff. Queue backlog and a late `nack` on an expired lease add to it, so
  it is the minimum retention, not a bound.
- `ordered=True` keeps per-`ordering_key` order: a job is not delivered while an earlier job with
  the same key is still in the queue, leased or waiting for its redelivery. Jobs with other keys,
  or none, pass it.
- The consumer's steps are separate (`take`, `apply`, `queue.ack`) so a test can stop a worker
  between any two; `process` and `step` run them in a row. Time comes from `clock=`, so tests and
  the demo drive every step with a `ManualClock` and nothing sleeps.

## Failure modes

| Mode | What happens |
|---|---|
| Crash between effect and ack | The effect has happened but the queue does not know. The lease runs out and another worker runs the job again: a second charge, a second email. At-least-once means exactly this. |
| Lease shorter than the job | The queue cannot tell a slow worker from a dead one. The lease runs out mid-job, a second worker takes the job, and both run it at once; the first worker's ack is then refused. |
| Dedupe retention shorter than the redelivery window | The store forgets the key before the last duplicate arrives, so the duplicate runs the effect again. Retention must outlast leases plus backoffs for every allowed delivery, with headroom for queue backlog and late nacks. |
| Poison job without a max-delivery count | A job that always fails (bad payload, a bug) is redelivered forever, using a worker each time and never alerting anyone. |
| Retry overtakes later jobs | A failed job waits out its backoff while later jobs for the same key are delivered: an account sees "close" before "open". A plain queue is FIFO only when nothing fails. |
| Dedupe check and effect not atomic | If the effect commits and the worker dies before the key is recorded, the dedupe store never learns of it. Here nothing can fail between the two; in a real system they go in one transaction (or the effect itself is keyed, as in a unique constraint). |
| Dead-lettering a job that is still running | With a lease shorter than the job, every lease runs out while a worker is busy; the job uses up its deliveries and lands in the dead-letter list though nothing is wrong with it (see the 0.5s row of the benchmark). |

## Trade-offs

- **Lease length**: a short lease redelivers a crashed job fast, but any job slower than it runs on
  two workers at once and can be dead-lettered while healthy. A long lease is safe for slow jobs and
  leaves a crashed job invisible for the whole lease. The usual answer is a modest lease that a
  worker extends while it is still working (a heartbeat); not implemented here.
- **At-least-once vs at-most-once**: ack before the effect and a crash loses the job (at most once);
  ack after and a crash repeats it (at least once). "Exactly once" is at-least-once delivery plus an
  idempotent effect, which is what the idempotency key buys.
- **Dedupe retention**: longer retention catches later duplicates and costs memory in proportion to
  the job rate. It must cover the redelivery window with headroom for backlog, and producer retries
  too if the producer reuses the key when it re-enqueues.
- **Max deliveries**: too low dead-letters jobs that would pass after a transient outage; too high
  (or none) lets a poison job burn workers. A permanent error can go to the dead-letter list at once,
  using a classifier like `syslab.retry.is_retryable`; here every failure counts toward the limit.
- **Ordering**: per-key order costs head-of-line blocking: one failing job holds every later job for
  its key until it succeeds or is dead-lettered. Global order would cost all parallelism. Keys keep
  the blocking to one account or one document.
- **Redelivery backoff**: an immediate redelivery hammers a dependency that is down; exponential
  backoff (with jitter when many jobs failed together, as in `syslab.retry`) spreads them out, at
  the price of a longer delay for each job.

## Failure switches

`python demos/jobqueue_demo.py --switch NAME`. Each switch prints the failing side, then the fixed
side.

Predict first: each row gives the command and the question. Run it, then open the answer, which
names the test that pins the behaviour. `tests/test_demos.py` fails if a demo drifts from the
outcome quoted here.

| Run | Predict | Answer |
|---|---|---|
| `--switch crash-before-ack` | A worker charges the card, then crashes before it acks; 30s later the lease runs out and another worker takes the job. How many charges without an idempotency key, and with one? | <details><summary>outcome, test</summary>Twice without a key; once with one, because the dedupe store knows the key and the redelivery is acked as a duplicate. Pinned by <code>tests/test_jobqueue.py::test_a_crash_between_effect_and_ack_applies_the_effect_twice_without_a_key</code>.</details> |
| `--switch short-lease` | A job takes 3s; a second worker polls at t=2s. How many workers run the job at once with a 1s lease, and with a 10s lease? | <details><summary>outcome, test</summary>2 with a 1s lease (and the first worker's ack is refused); 1 with a 10s lease. Pinned by <code>tests/test_jobqueue.py::test_a_lease_shorter_than_the_job_lets_two_workers_run_it_at_once</code>.</details> |
| `--switch short-retention` | 30s leases, max 3 deliveries; a worker sends the email and crashes before acking. How many emails with a 10s dedupe retention, and with one longer than the redelivery window? | <details><summary>outcome, test</summary>Twice with 10s retention: the key is gone by the redelivery at 30s. Once with retention past the 63s redelivery window. Pinned by <code>tests/test_jobqueue.py::test_dedupe_retention_shorter_than_the_redelivery_window_lets_the_duplicate_through</code>.</details> |
| `--switch poison` | A job's handler always raises; 30s leases, backoff from 1s capped at 60s. How many deliveries in the first hour without a max-delivery count, and with max 5? | <details><summary>outcome, test</summary>65 without a limit, and it is still queued; with max 5, 5 deliveries and then the dead-letter list. Pinned by <code>tests/test_jobqueue.py::test_a_poison_job_without_a_max_delivery_count_is_redelivered_forever</code>.</details> |
| `--switch out-of-order` | Updates 1, 2, 3 to one account; update 1 fails once and is retried after a 1s backoff. In what order are they applied by a plain queue, and by one ordered by account? | <details><summary>outcome, test</summary>Plain queue: 2, 3, 1 (the retry overtaken by the later updates). Ordered by account: 1, 2, 3. Pinned by <code>tests/test_jobqueue.py::test_a_retried_job_overtakes_later_ones_unless_the_queue_keeps_per_key_order</code>.</details> |

`python benchmarks/bench_jobqueue.py` prints, per lease length, what 20 workers do with 2000 jobs
when 5% of jobs are slow and 2% of workers crash between effect and ack: deliveries, duplicate
effects without and with an idempotency key, dead letters, how long the queue took to drain and
the jobs per second. Simulated time, so the rows are the same on every machine.

## Questions to be able to answer

Why can a queue promise at-least-once or at-most-once delivery but not exactly-once, and where does
"exactly once" come from in practice? How long should a lease be, and what does a worker do when a
job may run longer? How long must a dedupe store keep a key, and what does that cost at 10,000 jobs
a second? Why does the dedupe record have to commit with the effect? What should happen to a job
that fails every time, and who finds out? How do you keep per-account order without giving up
parallelism, and what does one failing job do to its account? Why does the benchmark's shortest
lease dead-letter jobs that never failed?
