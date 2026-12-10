# LRU cache with TTL

`LRUCache(capacity, ttl=None, clock=...)` in [`lru.py`](lru.py).

## How it works

- One `OrderedDict`: a hash map whose entries are also a doubly linked list. Newest at the right,
  eviction victim at the left. `get`, `put`, `delete` are O(1).
- `get` moves the key to the right end. `put` of a new key into a full cache evicts the left end.
  Overwriting a key refreshes its recency and its TTL.
- TTL: each entry stores `expires_at = now + ttl`. Alive while `now < expires_at`; at exactly
  `expires_at` it is already expired. `get` does **not** renew the TTL (that would be a sliding
  expiry, a different feature).
- Expiry is **lazy**: nothing runs in the background. An expired entry is dropped when it is read,
  or when it reaches the LRU end and gets evicted. `len()` counts dead entries too;
  `purge_expired()` is the O(n) eager sweep.
- `capacity=0` is legal and stores nothing. A single `RLock` guards everything.
- `get_or_load(key, loader)` is read-through with single-flight: concurrent misses on one key
  share one loader call.

## Failure modes

| Mode | What happens |
|---|---|
| Dead entries hold capacity | Lazy expiry: a cache of expired entries is "full" and evicts live ones as new keys arrive. |
| Clock stepped forward | Everything expires early: a wave of misses hits the backend. |
| Clock stepped back | Entries live longer than their TTL: stale data served. Use a monotonic clock (the default), not wall time. |
| Cache stampede | A hot key expires, N requests miss together, all call the backend. |
| Loader error | Not cached. Waiters on the in-flight call get the same exception; the next caller retries. |
| Scan pollution | One pass over many cold keys flushes the whole working set. LRU has no scan resistance. |
| Global lock | One lock means reads serialise. Fine here, a bottleneck at high thread counts. |

## Trade-offs

- **Lazy vs eager expiry**: lazy is O(1) and needs no thread, at the cost of memory held by dead
  entries. Eager (timer or heap of expiry times) frees memory sooner and costs complexity.
- **LRU vs LFU vs FIFO**: LRU adapts to recency and is cheap; LFU resists scans but is slow to
  forget old hot keys; FIFO is simplest and ignores reuse entirely (see the `no-touch` switch).
- **TTL jitter**: entries written together expire together. Adding random jitter to the TTL
  spreads the misses; this lab does not, so you can see the cliff.
- **Single-flight** removes the cache stampede within one process only. Across processes you need a lock,
  request coalescing at a proxy, or serving stale while one caller refreshes.

## Failure switches

All in `demos/cache_demo.py` (`python demos/cache_demo.py --switch NAME`). The buggy classes are in
[`faults.py`](faults.py) and are one overridden method each.

Predict first: each row gives the command and the question. Run it, then open the answer, which
names the test that pins the behaviour. `tests/test_demos.py` fails if a demo drifts from the
outcome quoted here.

| Run | Predict | Answer |
|---|---|---|
| `--switch baseline` | Correct LRU of capacity 3, a hot key read after each of 49 cold writes: what hit rate? | <details><summary>outcome, test</summary>100% hit rate: the hot key is always the most recent, never the victim. Pinned by <code>tests/test_lru.py::test_lru_keeps_the_hot_key_on_a_loop_bigger_than_the_cache</code>.</details> |
| `--switch wrong-victim` | `EvictsMostRecent` picks the newest entry as the victim. Same loop: what hit rate? | <details><summary>outcome, test</summary>Hit rate collapses (~4%): the hot key was just read, so it goes first. Pinned by <code>tests/test_lru.py::test_evicts_most_recent_variant_collapses_the_hit_rate_on_a_hot_key_loop</code>.</details> |
| `--switch no-touch` | `ForgetsToTouch`: `get` does not refresh recency. Same loop: what hit rate? | <details><summary>outcome, test</summary>The same collapse (~4%): without the touch it is FIFO, and the hot key ages out on schedule. Pinned by <code>tests/test_lru.py::test_forgets_to_touch_variant_collapses_the_hit_rate_on_a_hot_key_loop</code>.</details> |
| `--switch clock-skew` | `SkewedClock` under a 60s-TTL session: what does `get` return after a +1h step, and after a -2h step plus 500s of real time? | <details><summary>outcome, test</summary>+1h: <code>None</code>, a live session thrown away early. -2h: the session is still served 500s later, stale data. Pinned by <code>tests/test_lru.py::test_skewed_clock_forward_expires_a_live_entry_and_back_serves_a_stale_one</code>.</details> |
| `--switch stampede` | 20 threads miss one key together, single-flight on: how many backend calls? | <details><summary>outcome, test</summary>One: the other 19 wait for the leader's load. Pinned by <code>tests/test_lru.py::test_single_flight_collapses_concurrent_misses_to_one_load</code>.</details> |
| `--switch stampede --no-single-flight` | The same 20 threads, single-flight off: how many backend calls? | <details><summary>outcome, test</summary>More than one: every thread that misses before the first load returns calls the backend (20 of 20 here). Pinned by <code>tests/test_lru.py::test_without_single_flight_every_concurrent_miss_hits_the_backend</code>.</details> |

`python benchmarks/bench_cache.py` prints throughput and the hit-rate gap between the correct
cache and both faulty ones on a skewed workload.

## Questions to be able to answer

Why `OrderedDict` and not a list? What breaks if `put` of an existing key forgets to refresh? Why
is `time.time()` the wrong default clock? How would you add per-key locking to cut contention? How
do you keep the stampede from reforming when single-flight's leader fails?
