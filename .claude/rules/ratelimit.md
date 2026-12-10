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

Behaviour, failure modes and trade-offs: [python/syslab/ratelimit/README.md](../../python/syslab/ratelimit/README.md).

- `GuardedLimiter` applies a `FailPolicy` only when the inner limiter raises. A rejection is a normal
  `False`, never an error to guard.
- A new failure switch gets a test next to the limiter it breaks (`FlakyLimiter` for outages,
  `SkewedClock` for steps), a row in the README switch table (command, predict question, collapsed
  answer naming that test) and a row in `tests/test_demos.py` checking its outcome.
