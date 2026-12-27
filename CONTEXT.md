# Fundamentals
A systems-fundamentals lab: small standard-library reference implementations of classic interview systems (an LRU cache with TTL and its cache-aside write path, rate limiters, retry with backoff, an idempotent job queue, consistent-hash sharding, async Python pitfalls and an LLM gateway), each with tests, a benchmark and failure-injection switches, plus a separate folder for the owner's hand-written solutions. The glossary covers the `syslab` Python package and the exercises rule.

## Language

**Lab**:
The agent-built `python/` part (package `syslab`), written to be read, broken and reasoned about, not copied.
_Avoid_: Python systems lab, systems fundamentals lab (README titles for the same thing)

**Exercises**:
The `exercises/` folder: the owner's hand-written rate limiter and LRU/TTL cache, starting empty with only test skeletons.

**AI reviews, never writes**:
The rule for the exercises folder: AI may review, question and suggest tests, but no AI-generated solution code goes there.

**Clock**:
An injectable zero-argument callable returning seconds as a float; every time-dependent class takes `clock=`. Production uses the monotonic clock.

**ManualClock**:
A clock that moves only when told to and may go backwards (`advance`, `set`); used by tests and demos.

**SkewedClock**:
A clock wrapper that adds an offset, simulating a wall-clock step (`skew(+3600)`, `skew(-5)`).

**LRUCache**:
A fixed-capacity cache that evicts the least recently used entry, with an optional per-entry TTL.

**TTL**:
Per-entry time to live: an entry expires `ttl` seconds after it was written, is alive strictly before that instant, and a read does not renew it.

**Lazy expiry**:
Expired entries are dropped only when read, when they reach the eviction end, or when an explicit sweep is requested; nothing runs in the background, so dead entries still count toward the size until then.

**Single-flight**:
On a read-through miss, concurrent misses on one key share a single loader call, so one process sends the backend one request per key.
_Avoid_: request coalescing (named in the README only for the cross-process alternative)

**Cache stampede**:
Many concurrent misses on one key reach the backend together, typically when a hot key expires. **Single-flight** fixes it within one process.
_Avoid_: thundering herd, herd

**Backing store**:
The source of truth a cache sits in front of. Here `BackingStore` in `syslab/cache_aside.py`: a dict with a version per key, which each write bumps.

**Cache-aside**:
The caller reads the cache, loads from the **Backing store** on a miss and fills the cache itself; a write updates the store, then deletes the key from the cache (**Invalidation**) instead of writing the new value into it. Spelled `CacheAside` in code.
_Avoid_: lazy loading (the read half under another name)

**Invalidation**:
Removing a cached entry because the **Backing store** changed, so the next read misses and loads the new value. Here a delete on write; without one, the old value is served until its **TTL** runs out.

**Stale fill**:
The **Cache-aside** race where a reader loads a value, a write updates the store and invalidates, and then the reader fills the cache with the value it loaded before the write; the old value is served until its **TTL** runs out.
_Avoid_: stale set, cache poisoning (a security term)

**Versioned fill**:
The **Stale fill** mitigation here: the cache side remembers the newest version it has seen for each key, from writes and fills, and refuses a fill that carries an older one. `versioned_fill=` on `CacheAside`.

**Write-through**:
A write updates the **Backing store** and the cache together before it returns, so the next read hits the new value. Not implemented in the lab.

**Write-back**:
A write updates the cache and returns; the **Backing store** is updated later, often in batches. Fast writes, and a crash loses what was not yet written back. Not implemented in the lab.
_Avoid_: write-behind (the same thing)

**Retry storm**:
Rejected or failed callers retry in lockstep, because each was told the same wait or computes it by the same formula, so the next attempt is another overload. **Jitter** on the wait fixes it.
_Avoid_: retry herd, herd

**Retryable error**:
An error that may not happen on the next attempt (a lost connection, a timeout, a rejection with a **retry_after**); only these are retried. An error that fails the same way every time (bad input, not found) is not retried.
_Avoid_: transient error

**Backoff**:
The wait before the next attempt, growing with each retry: constant, exponential (each wait a factor longer than the last), and capped at a maximum.

**Jitter**:
A random spread added to a wait or a **TTL** so that callers or entries that started together do not act together. Full jitter draws the whole wait at random from zero up to the **Backoff** value.

**Deadline**:
The overall time budget for an operation, retries included, counted from its first attempt; no attempt starts once it has passed. Distinct from a maximum number of attempts, which bounds calls, not time.

**Retry amplification**:
Each layer of a call chain retries a failure from the layer below, which already retried, so the attempts multiply: 3 layers of 3 attempts make 27 calls at the bottom.
_Avoid_: retry explosion

**Idempotent operation**:
An operation that has the same effect applied once or several times, so it is safe to retry after a lost response; a charge is made idempotent by an **Idempotency key** sent on every attempt.

**Job queue**:
The `syslab/jobqueue/` part: producers enqueue jobs, workers take them one at a time, and the queue redelivers a job until a worker acks it. Spelled `JobQueue` in code.
_Avoid_: message queue, task queue (the same thing under other products' names)

**At-least-once delivery**:
The **Job queue**'s guarantee: every job is delivered until it is acked, so a job may be delivered, and its effect applied, more than once. At-most-once (ack before the effect) loses jobs instead; "exactly once" is at-least-once plus an **Idempotent operation**.

**Lease**:
One delivery of a job to one worker, during which no other worker sees it. It lasts the **Visibility timeout**; when it runs out the job is visible again and is redelivered. An ack or nack from a worker whose lease was taken over is refused.

**Visibility timeout**:
How long a **Lease** lasts, `visibility_timeout=` in code. Too short and a slow job runs on two workers at once; too long and a crashed worker's job waits out the whole lease.
_Avoid_: lease timeout (say **Lease** for the delivery, **Visibility timeout** for its length)

**Ack / nack**:
A worker's answer for a **Lease**: ack removes the job (done); nack hands it back early (failed), and it is redelivered after a **Backoff**. A crash sends neither, so the **Lease** runs out.

**Idempotency key**:
A key that names one effect (a payment, an email), made once by the producer and carried by every attempt or delivery of it, so the consumer can tell a duplicate from new work. `idempotency_key=` on a job.

**Dedupe store**:
The consumer's record of the **Idempotency key**s it has processed, each kept for a retention; a delivery whose key it still holds is acked without running the effect. Spelled `DedupeStore` in code.

**Redelivery window**:
How long a duplicate of a job takes to arrive after its first delivery when a worker takes it the moment it becomes visible: per redelivery, a whole **Visibility timeout** plus the longest **Backoff**. Queue backlog and a late nack on an expired lease add to it, so it is the minimum **Dedupe store** retention, not a bound: shorter forgets the key too early, and real retention needs headroom. `JobQueue.redelivery_window()`.

**Max deliveries**:
How many times the **Job queue** delivers one job before it gives up and moves it to the **Dead letter** list. `max_deliveries=None` means no limit.

**Poison job**:
A job that fails on every delivery (a payload the handler cannot parse, a bug); without **Max deliveries** it is redelivered forever.

**Dead letter**:
A job set aside after using up its **Max deliveries**, kept for a human to look at instead of being delivered again. `JobQueue.dead_letters`.
_Avoid_: DLQ (spell it out)

**Ordering key**:
A key grouping jobs whose order matters (one account); with `ordered=True` a job is not delivered while an earlier job with its key is still in the queue. Without it, a retried job is overtaken by later ones.

**Token bucket**:
A limiter that holds up to a capacity of tokens, starts full, charges each request a cost in tokens and refills at a steady rate; it allows a burst up to its capacity, then the sustained rate.

**Sliding-window log**:
A limiter that remembers when it accepted each recent request and accepts while fewer than its limit fall inside the trailing window. Exact, with memory that grows with the limit.

**retry_after**:
How long a rejected caller should wait before the next request would be allowed.

**Fail open / fail closed**:
The decision when the limiter itself breaks: fail open lets traffic through, fail closed rejects it. Spelled `FailPolicy.OPEN` / `FailPolicy.CLOSED` in code and `--fail open|closed` on the demo.

**GuardedLimiter**:
A limiter wrapper that applies **Fail open / fail closed** when its inner limiter breaks, and counts those breakages.

**FlakyLimiter**:
A test double whose limiter can be switched down to simulate a backend outage.

**Tick**:
One pass through the event loop, `await asyncio.sleep(0)`: the unit of fake I/O delay in `syslab/async_pitfalls/`, so a test counts ticks and never waits for wall time.

**Blocked loop**:
A synchronous call inside a coroutine holds the event loop's only thread, so every other task waits until it returns; `asyncio.to_thread` moves it off the loop.
_Avoid_: frozen loop

**Backpressure**:
A bound on work in flight (a semaphore, a queue with a size limit) that makes a producer wait instead of flooding a backend with everything at once.

**Swallowed cancellation**:
A task that catches `CancelledError` and carries on, so it is still alive after shutdown cancelled it.

**Failure switch**:
A named `--switch` option on a demo that turns on one plausible failure so its effect can be observed (`wrong-victim`, `no-touch`, `clock-skew`, `stampede`, `scan`, `dead-entries`, `synchronized-expiry`, `stale-fill`, `burst`, `outage`, `retry-storm`, `edge-burst`, `distributed`, `amplification`, `non-idempotent`, `no-deadline`, `ignore-retry-after`, `crash-before-ack`, `short-lease`, `short-retention`, `poison`, `out-of-order`, `blocked-loop`, `lost-await`, `no-backpressure`, `timeout-leak`, `swallowed-cancel`).

**Failure-injection variant**:
A deliberately buggy **LRUCache** or limiter that differs from the correct one in exactly one behaviour (`EvictsMostRecent`, `ForgetsToTouch` in `syslab/cache/faults.py`; `FixedWindow`, a **Sliding-window log** that forgets at fixed window boundaries, in `syslab/ratelimit_faults.py`), selected by a failure switch.

**Hash ring**:
The `syslab/sharding/` part: keys and nodes hashed onto one circle; a key belongs to the first node point clockwise from it. Spelled `HashRing` in code. Adding or removing a node moves about 1/N of the keys, where `hash % N` (**Modulo hashing**) moves most.
_Avoid_: consistent hash (the technique, not the structure)

**Virtual node**:
One of many points a physical node holds on the **Hash ring**, so its arcs are many and small: load evens out and a leaving node's keys spread over every survivor. Without them (one point per node) load skews and a removed node's keys land on one neighbour.
_Avoid_: vnode in prose (it is the `vnodes=` parameter name)

**Hot key**:
A key that draws a large share of requests. Placement balances keys, not requests, so one hot key overloads its owner on any ring; it is split into copies or cached.

**Gateway**:
The `syslab/gateway/` part: the request path in front of model backends, with a cache, a per-tenant **Quota**, routing with fallback and a **Trace**. Spelled `Gateway` in code. The backends are `FakeBackend`s on a **ManualClock**.
_Avoid_: proxy, router (one step of it)

**Fallback**:
Sending a request to the next backend, in routing order, when one fails or answers 429. A fallback budget (`fallback_budget=`) bounds how many requests a **Gateway** fails over, so they do not become a **Fallback storm**.

**Fallback storm**:
Every client's request failing over to the second backend in one instant, so it rejects its own callers as well. `fallback_budget=` on the **Gateway** prevents it.

**Quota**:
A tenant's allowance of tokens, one **Token bucket** per tenant, charged the request's estimated tokens before any backend is called. Counted per request instead, a long prompt passes.

**Trace**:
The ordered spans (cache, quota, each backend attempt) one request produced, timed by the **Clock**. `Result.trace` in code.

**Load shedding**:
Rejecting a request at once because the queue in front of the server is full (`max_queue=`), so the requests that are admitted keep a bounded wait. Without it the queue and p99 latency grow for as long as the overload lasts.

## Relationships
- The **Lab** is studied by predicting what a **Failure switch** will do, running it, then reading the test that pins it.
- A **Failure switch** such as `wrong-victim` or `no-touch` selects a **Failure-injection variant** of **LRUCache**; `clock-skew` uses **SkewedClock**; `outage` uses **FlakyLimiter**; `stampede` shows a **Cache stampede** with and without **Single-flight**; `retry-storm` shows a **Retry storm** on a drained **Token bucket**, and in the retry demo the same callers with and without **Jitter**; `edge-burst` selects `FixedWindow` beside the **Sliding-window log**.
- **LRUCache**, the **Token bucket** and the **Sliding-window log** all take a **Clock**, which tests replace with **ManualClock**.
- **LRUCache** combines **TTL** with **Lazy expiry** and **Single-flight** loading to limit a **Cache stampede** within one process.
- **Cache-aside** puts **LRUCache** in front of a **Backing store** and keeps it fresh by **Invalidation** on write; `stale-fill` shows a **Stale fill** with a plain fill and with a **Versioned fill**, and **Write-through** and **Write-back** are the other write paths.
- Every caller rejected by a limiter at the same moment is told the same **retry_after**, which turns into a **Retry storm** unless the wait is jittered.
- A retry waits a **Backoff** (with or without **Jitter**) after a **Retryable error**, at least the **retry_after** when one is given, and stops at its attempt limit or its **Deadline**, whichever comes first.
- Retrying only pays when the operation is an **Idempotent operation** and when one layer of the chain retries, not every layer (**Retry amplification**).
- The **Job queue** gives **At-least-once delivery** through **Lease**s that run out after the **Visibility timeout**; a nacked job waits a **Backoff** from the retry part before its redelivery, and a **Poison job** stops at **Max deliveries** as a **Dead letter**.
- The consumer turns **At-least-once delivery** into one effect per **Idempotency key** with a **Dedupe store** whose retention covers the **Redelivery window** with headroom; `crash-before-ack`, `short-lease`, `short-retention`, `poison` and `out-of-order` each break one link of that chain.
- A **GuardedLimiter** wraps a limiter and applies its **Fail open / fail closed** decision.
- A **Hash ring** gives every key one owner and moves about 1/N of the keys when a node joins; **Virtual node**s even its load, and a **Hot key** overloads one node on any ring. Sharding tenants across rate limiters with a ring makes each tenant's limit hold once, where N copies allow N times it.
- The **Exercises** folder mirrors the **Lab**'s two topics but is written by hand under the **AI reviews, never writes** rule.
- The **Gateway** spends a **Quota** (a **Token bucket** per tenant) before it calls a backend, moves to the next backend by **Fallback** (retried with the lab's own `retry`), and records each step in a **Trace**; `fallback-storm` shows a **Fallback storm** with and without a fallback budget, and `unbounded-queue` shows **Load shedding** against a queue with no bound.
