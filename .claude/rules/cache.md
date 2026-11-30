---
paths:
  - "python/syslab/cache/**"
  - "python/tests/test_lru.py"
  - "python/demos/cache_demo.py"
  - "python/benchmarks/bench_cache.py"
---

# LRU/TTL cache

- TTL boundary: an entry is alive while `now < expires_at`, so at exactly `expires_at` it is expired.
  A read never renews it; renewing is sliding expiry, a different feature.
- Expiry is lazy. `len()` counts dead entries, and dead entries hold capacity until read, evicted or
  `purge_expired()`. A test that expects `len()` to drop on expiry is wrong, not the cache.
- Recency and eviction go through two internal methods, `_touch` and `_pick_victim`. A failure-injection
  variant in `faults.py` overrides exactly one of them and nothing else, so the bug it shows is one line.
- A new variant gets a `--switch` in `cache_demo.py` and a test in `test_lru.py` that pins the hit-rate
  or ordering it breaks. The README switch table lists it in the same change.
- `get_or_load` shares one loader call per key among concurrent misses and caches no exception.
  Concurrency tests order threads with `threading.Event` and `Barrier`; a bare `sleep` makes them flaky.
