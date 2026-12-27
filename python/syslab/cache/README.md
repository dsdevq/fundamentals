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

## Write path: cache-aside

`BackingStore` and `CacheAside` in [`../cache_aside.py`](../cache_aside.py), next to this package and
built on `LRUCache` unchanged.

- `BackingStore` is the source of truth: a dict with a version per key; each write bumps it.
- `CacheAside.read` looks the key up in the cache; on a miss it loads value and version from the
  store and fills the cache. The three steps are public (`lookup`, `load`, `fill`) so a test can
  stop a reader between them.
- `CacheAside.write` updates the store, then deletes the key from the cache (invalidation). It
  deletes rather than writes the new value in, so two racing writers cannot leave the cache holding
  the loser's value; the next read loads whatever the store has.
- The stale fill: a reader loads version 1, a write stores version 2 and deletes the key, then the
  reader fills version 1. The delete happened before the fill, so nothing removes it: the old
  value is served until its TTL runs out.
- Mitigation, `versioned_fill=True` (the default): the cache side remembers the newest version it
  has seen per key, from writes and fills, and refuses an older fill. Chosen over a lease and a
  delayed second delete: it uses the version the store already keeps, refuses exactly the stale
  fills whatever the timing, and needs no extra round trip. A lease (the cache hands a token to the
  first miss and a delete voids it) works as well but needs cache-server support; a delayed second
  delete only works when the reader is faster than the delay, which is a timing guess.
- The cost: one remembered version per key ever written or filled, never dropped here. A real
  cache keeps it with the entry (a tombstone with its own TTL) or compares versions in the server
  (a compare-and-set).

### Write strategies

| Strategy | Write does | Read after a write | Failure mode |
|---|---|---|---|
| Cache-aside, delete on write (implemented) | Store, then delete the cache key | Misses once, loads the new value | Stale fill: a slow reader puts back a value it read before the write. The delete can also fail after the store write, leaving the old value until the TTL. |
| Write-through | Store and cache together, before returning | Hits the new value | Slower writes (two systems per write). Fills the cache with values nobody reads. Two racing writers can leave the cache and store disagreeing unless writes are ordered. |
| Write-back | Cache only; the store later, often in batches | Hits the new value | A crash before the flush loses acknowledged writes. Other readers of the store see old data until the flush. |

## Failure modes

| Mode | What happens |
|---|---|
| Dead entries hold capacity | Lazy expiry: a cache of expired entries is "full" and evicts live ones as new keys arrive. |
| Clock stepped forward | Everything expires early: a wave of misses hits the backend. |
| Clock stepped back | Entries live longer than their TTL: stale data served. Use a monotonic clock (the default), not wall time. |
| Cache stampede | A hot key expires, N requests miss together, all call the backend. |
| Loader error | Not cached. Waiters on the in-flight call get the same exception; the next caller retries. |
| Stale fill | Cache-aside: a reader loads, a write updates the store and deletes the key, then the reader fills the old value. It is served until the TTL. `versioned_fill` refuses the old fill. |
| Failed invalidation | Cache-aside: the store write succeeds and the delete is lost (crash, network). The old value is served until the TTL; the TTL is the backstop. |
| Write-back crash | Writes acknowledged from the cache are lost if it dies before they reach the store. |
| Scan pollution | One pass over many cold keys flushes the whole working set. LRU has no scan resistance. |
| Global lock | One lock means reads serialise. Fine here, a bottleneck at high thread counts. Prose only: CPython's GIL hides the contention, so no switch shows it. |

## Trade-offs

- **Lazy vs eager expiry**: lazy is O(1) and needs no thread, at the cost of memory held by dead
  entries. Eager (timer or heap of expiry times) frees memory sooner and costs complexity.
- **LRU vs LFU vs FIFO**: LRU adapts to recency and is cheap; LFU resists scans but is slow to
  forget old hot keys; FIFO is simplest and ignores reuse entirely (see the `no-touch` switch).
- **TTL jitter**: entries written together expire together. Adding random jitter to the TTL
  spreads the misses. The `synchronized-expiry` switch shows the cliff without jitter and the spread with it.
- **Write path**: cache-aside with delete on write keeps the store as the one place values are
  written and caches only what is read, at the cost of a miss after every write and the stale-fill
  race. Write-through makes the next read a hit and doubles write latency. Write-back makes writes
  fast and turns a cache crash into data loss. A TTL bounds how long any of their stale values last.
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
| `--switch stale-fill` | A reader misses and loads price 100; before it fills, a write sets 120 and deletes the key; then the reader fills 100. What does a read 59s later (60s TTL) get with a plain fill, and with a versioned fill? | <details><summary>outcome, test</summary>Plain fill: 100, the old value, served until the TTL runs out at 60s. Versioned fill: 120, because the old fill is refused. Pinned by <code>tests/test_cache_aside.py::test_stale_fill_serves_the_old_value_after_a_write_unless_the_fill_is_versioned</code>.</details> |
| `--switch scan` | A working set of 3 hot keys in a cache of 4, then one pass over 20 cold keys, each read once: how many of the 3 hot keys still hit after the pass? | <details><summary>outcome, test</summary>Working set 3 of 3 hits before the scan, 0 of 3 after: LRU keeps no record of reuse, so a pass of keys read once evicts the hot ones. Pinned by <code>tests/test_lru.py::test_one_scan_over_cold_keys_flushes_the_working_set</code>.</details> |
| `--switch dead-entries` | A cache of 3: a live entry with no TTL (least recently used), and two entries that have expired. A fourth key arrives. Is the live entry still there? Then the same with `purge_expired()` called first. | <details><summary>outcome, test</summary>Lazy expiry evicts the live entry; `purge_expired()` first keeps it. The dead entries hold the capacity. Pinned by <code>tests/test_lru.py::test_dead_entries_evict_a_live_one_where_a_purge_first_keeps_it</code>.</details> |
| `--switch synchronized-expiry` | 100 entries written together with a 60s TTL, read once a second: how many misses land in the busiest second, with no TTL jitter, and with 50% jitter? | <details><summary>outcome, test</summary>No jitter: all 100 miss in one second. 50% jitter: at most 10 in any second. Pinned by <code>tests/test_lru.py::test_entries_written_together_miss_together_and_ttl_jitter_spreads_the_misses</code>.</details> |

`python benchmarks/bench_cache.py` prints throughput and the hit-rate gap between the correct
cache and both faulty ones on a skewed workload.

## Questions to be able to answer

Why `OrderedDict` and not a list? What breaks if `put` of an existing key forgets to refresh? Why
is `time.time()` the wrong default clock? How would you add per-key locking to cut contention? How
do you keep the stampede from reforming when single-flight's leader fails? Why delete the key on a
write instead of writing the new value in? Walk through the stale fill: which order of four steps
causes it, and what does each mitigation cost?
