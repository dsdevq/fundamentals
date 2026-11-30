---
paths:
  - "python/syslab/ratelimit/**"
  - "python/tests/test_token_bucket.py"
  - "python/tests/test_sliding_window.py"
  - "python/tests/test_guard.py"
  - "python/demos/ratelimit_demo.py"
  - "python/benchmarks/bench_ratelimit.py"
---

# Rate limiters

- Both limiters refill or expire lazily from the injected clock; neither owns a timer or a thread.
- The two limiters answer a clock stepping backwards differently on purpose: the bucket grants nothing
  and re-anchors, the window log freezes time and gets stricter. Do not unify them.
- `retry_after()` is what a rejected caller is told. Every rejected client gets the same value, which
  is the retry herd the `herd` switch shows.
- `GuardedLimiter` applies a `FailPolicy` only when the inner limiter raises. A rejection is a normal
  `False`, never an error to guard.
- Limiters are per-process, single key. State shared across processes needs an atomic read-modify-write,
  which is outside this lab; say so in the README rather than hiding it in code.
- A new failure switch gets a test next to the limiter it breaks (`FlakyLimiter` for outages,
  `SkewedClock` for steps) and a row in the README switch table.
