# Rate limiters

`TokenBucket` ([`token_bucket.py`](token_bucket.py)), `SlidingWindowLimiter`
([`sliding_window.py`](sliding_window.py)), and `GuardedLimiter` ([`guard.py`](guard.py)) for the
decision to fail open or fail closed. Single key each: one limiter instance per client, route or
tenant.

## How they work

**Token bucket** `TokenBucket(capacity, refill_rate)`. A bucket holds up to `capacity` tokens and
starts full. Each request takes `cost` tokens, or is rejected. Refill is computed lazily on each
call: `tokens = min(capacity, tokens + elapsed * rate)`. State is two numbers; O(1).
Allows a burst of `capacity`, then the sustained `refill_rate`. Idle time cannot be banked beyond
`capacity`.

**Sliding-window log** `SlidingWindowLimiter(limit, window)`. Keeps the timestamps of accepted
requests; drops those with `now - t >= window`; accepts if fewer than `limit` remain. Exact: no
interval of length `window` ever has more than `limit` accepted requests. O(limit) memory.
Rejected requests are not recorded.

**Guard** `GuardedLimiter(inner, FailPolicy.OPEN | CLOSED)`. If the limiter raises (think: its
Redis is down), `OPEN` allows the request and `CLOSED` rejects it.

## Failure modes

| Mode | What happens |
|---|---|
| Clock forward jump | Token bucket refills to full: a whole fresh burst. Window log expires everything. |
| Clock backward jump | Bucket grants nothing for that call and re-anchors (no freeze, no double count): the time since its last call before the jump is lost, then it refills at its rate. Its `retry_after` stays right. Window log freezes time until the clock catches up, so it gets *stricter*; its `retry_after` is the wait until the clock reaches the oldest request's expiry, so it includes the jump. |
| Burst at the edge | A fixed-window counter allows 2x `limit` across a boundary. The window log does not; the bucket allows `capacity` by design. |
| Retry storm | Every rejected client is told the same `retry_after` and returns together. Add jitter. |
| Limiter outage | Fail open: no protection exactly when the backend may be overloaded. Fail closed: your limiter is now a single point of failure for your whole API. |
| Distributed use | These are per-process. N servers each with limit L allow N*L overall; sharing state brings races (read-modify-write needs an atomic op or a Lua script). Sharding tenants across limiters with a hash ring gives each tenant one limiter: see [sharding](../sharding/README.md). |

## Trade-offs

| | Token bucket | Sliding-window log |
|---|---|---|
| Memory | O(1) | O(limit) |
| Burst | Up to `capacity`, tunable | None beyond `limit` per window |
| Accuracy | Rate is exact over time; bursts are permitted | Exact per window |
| Good for | APIs where short bursts are fine | Strict quotas, small limits |

Other options not implemented: fixed-window counter (cheapest, boundary 2x burst),
sliding-window counter (two counters weighted by overlap: O(1), approximate), leaky bucket (smooths
output instead of permitting bursts).

**Fail open or closed?** Open for protection that is "nice to have" (public read APIs, where an
outage of the limiter should not become an outage of the product). Closed when the limit protects
something that cannot take the overload (a payment provider, a login endpoint under brute force).

## Failure switches

`python demos/ratelimit_demo.py --switch NAME`

Predict first: each row gives the command and the question. Run it, then open the answer, which
names the test that pins the behaviour. `tests/test_demos.py` fails if a demo drifts from the
outcome quoted here.

| Run | Predict | Answer |
|---|---|---|
| `--switch burst` | Both at 5/s sustained, a bucket of 20 and a window of 5 per second: how many of an instant burst of 30 does each let through? | <details><summary>outcome, test</summary>Bucket 20, window 5. Pinned by <code>tests/test_token_bucket.py::test_instant_burst_bucket_allows_capacity_where_a_same_rate_window_allows_limit</code>.</details> |
| `--switch clock-skew` | Both drain 5 per 5s. Drain both, step the clock +1h, wait 5s, step it -2h, then wait 5s more: how many of 5 requests does each allow at each point, without and with the -2h step? | <details><summary>outcome, test</summary>Without the step, 5 of 5 at every point (+1h refills both fully). With it, both allow 0 just past the step; 5s later the bucket allows 5 (it lost the 5s before the step, then refilled at its rate) while the window still allows 0 (frozen until the clock catches up, 2h later). Pinned by <code>tests/test_sliding_window.py::test_skew_back_costs_the_bucket_one_refill_but_freezes_the_window_until_the_clock_catches_up</code>.</details> |
| `--switch outage --fail open` | `FlakyLimiter.down = True` under `FailPolicy.OPEN`: what happens to requests? | <details><summary>outcome, test</summary>Every request allowed: no protection during the outage. Pinned by <code>tests/test_guard.py::test_fail_open_lets_everything_through_during_outage</code>.</details> |
| `--switch outage --fail closed` | The same outage under `FailPolicy.CLOSED`: what happens to requests? | <details><summary>outcome, test</summary>Every request rejected, legitimate users included. Pinned by <code>tests/test_guard.py::test_fail_closed_rejects_everything_during_outage</code>.</details> |
| `--switch retry-storm` | A bucket of 10 at 10/s, drained; 1000 rejected clients all retry after the same `retry_after`: how many get in? | <details><summary>outcome, test</summary>1 allowed, 999 rejected again and retrying in lockstep (add jitter to Retry-After). Pinned by <code>tests/test_token_bucket.py::test_rejected_clients_all_retry_at_one_instant_and_mostly_fail_again</code>.</details> |
| `--switch edge-burst` | Both 5 per second. At t=0.9s send 10 requests, then at t=1.0s send 10 more: how many does each limiter allow in those 0.1s? | <details><summary>outcome, test</summary>Fixed window lets 10 through in 0.1s across a boundary, window log 5. Pinned by <code>tests/test_sliding_window.py::test_fixed_window_variant_allows_twice_the_limit_across_a_boundary_unlike_the_log</code>.</details> |
| `--switch distributed` | 30 requests spread over 3 servers, each with its own limit of 5 per second; then the same 30 through one shared limiter of 5 per second: how many are allowed each way? | <details><summary>outcome, test</summary>3 servers with their own limit of 5 let 15 through, one shared limiter 5. Pinned by <code>tests/test_sliding_window.py::test_n_per_process_limiters_allow_n_times_the_limit_where_one_shared_allows_it_once</code>.</details> |

`python benchmarks/bench_ratelimit.py` prints per-call cost and allowed fraction for both limiters
at 10x overload, and the window log's memory growth.

## Questions to be able to answer

Why lazy refill instead of a timer thread? Why is the bucket's `retry_after` the right value for a
`Retry-After` header and why does it still cause a retry storm? How would you make this correct across
servers (Redis `INCR`+`EXPIRE`, a Lua script, or a local bucket that periodically leases tokens)?
What does each limiter do when `cost > capacity`?
