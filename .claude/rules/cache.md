---
paths:
  - "python/syslab/cache/**"
  - "python/tests/test_lru.py"
  - "python/demos/cache_demo.py"
  - "python/benchmarks/bench_cache.py"
---

# LRU/TTL cache

Behaviour, failure modes and trade-offs: [python/syslab/cache/README.md](../../python/syslab/cache/README.md).

- Recency and eviction go through two internal methods, `_touch` and `_pick_victim`. A failure-injection
  variant in `faults.py` overrides exactly one of them and nothing else, so the bug it shows is one line.
- A new variant gets a `--switch` in `cache_demo.py` and a test in `test_lru.py` that pins the hit-rate
  or ordering it breaks. In the same change the README switch table gets its row (command, predict
  question, collapsed answer naming that test) and `tests/test_demos.py` a row checking its outcome.
- Concurrency tests order threads with `threading.Event` and `Barrier`; a bare `sleep` makes them flaky.
