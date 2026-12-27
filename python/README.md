# Python systems lab

Small reference implementations of classic interview systems, written to be read, broken and
reasoned about. Standard library only at runtime. Python 3.12+.

| Part | Code | Notes |
|---|---|---|
| LRU cache with per-entry TTL, cache-aside write path | `syslab/cache/`, `syslab/cache_aside.py` | [README](syslab/cache/README.md) |
| Token bucket + sliding-window rate limiters | `syslab/ratelimit/` | [README](syslab/ratelimit/README.md) |
| Retry with backoff | `syslab/retry/` | [README](syslab/retry/README.md) |
| Idempotent job queue | `syslab/jobqueue/` | [README](syslab/jobqueue/README.md) |
| Sharding with consistent hashing | `syslab/sharding/` | [README](syslab/sharding/README.md) |
| Async Python pitfalls (blocked loop, lost await, no backpressure, timeouts, cancellation, the GIL) | `syslab/async_pitfalls/` | [README](syslab/async_pitfalls/README.md) |
| LLM gateway: routing, fallback, token quotas, batching, tracing | `syslab/gateway/` | [README](syslab/gateway/README.md) |

## Setup

```sh
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"      # installs pytest, ruff and mypy
pytest                       # tests; warnings are errors
ruff check . && ruff format --check .
mypy                         # strict; config in pyproject.toml
python benchmarks/bench_cache.py
python benchmarks/bench_ratelimit.py
python benchmarks/bench_retry.py
python benchmarks/bench_jobqueue.py
python benchmarks/bench_sharding.py
python benchmarks/bench_gil.py
python benchmarks/bench_gateway.py
python demos/cache_demo.py --switch wrong-victim      # failure switches, see part READMEs
python demos/ratelimit_demo.py --switch outage --fail closed
python demos/retry_demo.py --switch retry-storm
python demos/jobqueue_demo.py --switch crash-before-ack
python demos/sharding_demo.py --switch modulo
python demos/async_demo.py --switch blocked-loop
python demos/gateway_demo.py --switch fallback-storm
```

## Layout

- `syslab/clock.py` - the injectable clock. Every time-dependent class takes `clock=`; `retry` also
  takes `sleep=` and `random=`, and `JobQueue` takes `random=` for its redelivery jitter.
  `ManualClock` (moves only when told, can go backwards) and `SkewedClock` (offset switch).
- `syslab/ratelimit_faults.py` - the limiters' failure-injection variants (`FixedWindow`), next to
  `syslab/ratelimit/` rather than in it; the cache's are in `syslab/cache/faults.py`.
- `syslab/cache_aside.py` - the cache's write path (`BackingStore`, `CacheAside`), next to
  `syslab/cache/` rather than in it, built on `LRUCache` unchanged.
- `syslab/gateway/` - the LLM gateway, built on `TokenBucket`, `retry` and `LRUCache` unchanged. Its
  `faults.py` holds the gateway variants, one overridden method each, like `syslab/cache/faults.py`.
- `tests/` - edge cases: capacity 0 and 1, TTL boundary, refill and burst, clock going backwards.
  `test_gates.py` checks that ruff, mypy and warnings-as-errors each block a bad file.
- `tests/domain/` - the owner-blessed cases, one test per numbered case; each docstring is the interview
  question with its input and expected result. Agents do not edit these.
- `benchmarks/` - micro-benchmarks that print results. Absolute numbers depend on the machine;
  compare the rows to each other, not to anyone else's table.
- `demos/` - one command per failure switch.

## How to study this

For each part: read the README, predict what a switch will do, run it, then read the test that
pins the behaviour. The interesting questions are in the "Trade-offs" and "Failure modes"
sections.
