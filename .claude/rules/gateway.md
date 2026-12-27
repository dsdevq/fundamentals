---
paths:
  - "python/syslab/gateway/**"
  - "python/tests/test_gateway.py"
  - "python/demos/gateway_demo.py"
  - "python/benchmarks/bench_gateway.py"
---

# LLM gateway

Behaviour, failure modes and trade-offs: [python/syslab/gateway/README.md](../../python/syslab/gateway/README.md).

- The gateway reuses `TokenBucket`, `retry` and `LRUCache` unchanged; a change that needs one of
  them to differ goes to that part, not a copy here.
- A failure variant in `faults.py` overrides exactly one of `_cache_key`, `_quota_cost` or
  `_record_attempt`. Overload and storm switches are configuration (a bound, a budget, a retry
  policy), not subclasses.
- A new switch gets a `--switch` in `gateway_demo.py`, a test in `test_gateway.py` where the faulty side
  loses to the fixed side, a README row (command, predict question, collapsed answer naming that
  test) and a row in `tests/test_demos.py`.
