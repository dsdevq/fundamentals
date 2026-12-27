# LLM gateway

`Gateway` in [`gateway.py`](gateway.py) is the request path in front of model backends: a cache, a
per-tenant token quota, then the backends in routing order with fallback, and a trace of every
step. [`backend.py`](backend.py) holds the fake backends it calls, [`quota.py`](quota.py) the
quota, [`models.py`](models.py) the request, response, errors and trace, and
[`serving.py`](serving.py) the load model of the queue in front of a model server (batching and
load shedding), which the demo, the tests and the benchmark share. Nothing here touches a network:
every backend is a fake on a `ManualClock` with a set latency, error rate, price and rate limit.

It reuses the lab's parts unchanged: [`TokenBucket`](../ratelimit/README.md) is the quota, the
backends' rate limit and the fallback budget, [`retry`](../retry/README.md) is the per-backend
retry, and [`LRUCache`](../cache/README.md) is the response cache.

## How it works

- Routing. `route="cost"` orders the backends by price per 1000 tokens, `route="latency"` by their
  latency, once at construction. The first is the primary; each later one is tried only when the
  one before it fails.
- Fallback. A backend call that raises `BackendError` (a 5xx, a dropped connection) or `Rejected`
  (a 429 with `retry_after`) counts as a failure of that backend. Each backend gets the gateway's
  `RetryPolicy` (default: one attempt, so the next backend is the retry); when it is spent the
  gateway moves to the next backend. When all fail, the `Result` carries the last error.
- Fallback budget. With `fallback_budget=` (a `TokenBucket`) every hop past the first spends one
  token; when the bucket is empty the gateway sheds the request with `FallbackShed`, a `Rejected`
  that says when the bucket refills, instead of calling the next backend.
- Quota. `TenantQuotas` gives each tenant a `TokenBucket` counted in tokens. The gateway charges
  `request.tokens` (prompt words plus `max_tokens`, the most the reply may use) before any backend
  is called, and answers `QuotaExceeded` (a `Rejected`) when the bucket cannot cover it. A request
  larger than the whole quota gets `retry_after=inf`, so a retrying client gives up at once.
- Cache. An answer is stored under `(tenant, prompt with runs of whitespace collapsed)`; a hit
  costs no quota and no backend call, and a failed call is never stored. The tenant is part of the
  key so one tenant never reads another's answer.
- Trace. `Result.trace` holds a `Span` for the cache lookup, the quota check and each backend
  attempt (name, start, end, status, backend), in order, timed by the same clock the backends
  advance. `trace.hops` lists the backends tried.
- `handle` never raises a backend's error; `result.unwrap()` raises it, which is how a client
  layer above sees the failure and runs its own `retry`.
- The queue. `ServingQueue` is the admission queue in front of one model server. A batch of `n`
  takes `setup + per_item * n` seconds and every request in it finishes together. A batch starts
  when the server is idle and either `max_batch` requests wait or the oldest has waited
  `max_wait`. With `max_queue` set, a request that arrives at a full queue is shed at once.
  `simulate(arrivals, ...)` runs it in simulated time and returns the latencies, the batch sizes
  and the shed count. The gateway object does not call it: it models what happens in front of a
  backend, next to the per-request path.

## Failure modes

| Mode | What happens |
|---|---|
| Fallback storm | The primary goes down and every client's request fails over to the second backend in the same instant. That backend, already serving its own callers, is pushed past its rate limit: it rejects most of the failover and its own callers with it. |
| Retry amplification | The gateway retries a failing backend and the client above it retries the gateway. 3 attempts at each layer is 9 calls at a backend that is already down. |
| Quota counted per request | A request is charged 1 whatever its size, so one 5000-token prompt costs the same as a 100-token one and a tenant can spend far more tokens than it was given. |
| Unbounded queue | When requests arrive faster than the server serves, the queue grows without limit and so does the time each request waits: p99 latency climbs for as long as the overload lasts, and every caller has long since timed out. |
| Oversized batch | A large batch waits for the fill (or `max_wait`) and then runs for as long as all its items take; every request in it, including the first to arrive, finishes with the last. |
| Cache key on the raw prompt | The same question typed with an extra space or a trailing newline is a different key, so it misses and pays for a backend call. |
| Trace without the fallback hop | The trace shows the primary's failed attempt and not the second backend that answered, so the request looks failed (or slow for no reason) and the cost of the fallback is invisible. |
| Static routing | The order is fixed at construction: a backend that is slow today is still tried first. Not modelled beyond `route=`. |

## Trade-offs

- **Route by cost vs latency**: cheapest first spends least and makes every request wait for the
  slow backend; fastest first is quick and pays the most. Both are static here; a real router
  uses measured latency and error rate, and sends a share of traffic by weight.
- **Fallback vs fail fast**: a fallback hides an outage from the caller and moves its load. A
  budget bounds that load and gives up some requests the second backend could have served; a
  second backend of a different model also changes the answers.
- **Retry at the gateway or at the client**: pick one layer. Gateway-only keeps clients simple and
  protects backends from every client's own policy; client-only needs the idempotency key and
  deadline of the caller. Both is the amplification switch.
- **Quota in tokens vs requests**: tokens match what the backends bill and what a long prompt costs,
  but the cost is an estimate until the reply is in (here the prompt plus `max_tokens`); a real
  gateway charges the estimate and refunds or bills the difference. Requests are trivial to count
  and easy to game.
- **Bounded vs unbounded queue**: a bound turns overload into fast, explicit rejections the client
  can retry elsewhere; no bound turns it into late answers nobody wants. The bound is a latency
  budget: roughly `max_queue / max_batch` batches of waiting.
- **Batch size**: a larger batch amortises the setup (higher throughput) and makes each request
  wait for the fill and for the whole batch (higher latency). Too small and the setup per request
  caps throughput below the load (see `bench_gateway.py`: at 8 requests a second, batches of 1
  never catch up). `max_wait` bounds how long a request waits for company.
- **Response cache vs prompt caching**: the cache here is exact-match on the whole prompt, so a
  hit skips the model. Provider prompt caching reuses the work on a shared prefix (the KV cache of
  the tokens already read) and still runs the model for the rest of the prompt. Normalising the
  key is safe for whitespace; folding case or punctuation can change what is being asked.
- **Cache per tenant vs shared**: sharing across tenants raises the hit rate and leaks one tenant's
  prompts to another through timing and content; keyed by tenant it does not.

## Failure switches

`python demos/gateway_demo.py --switch NAME`. Each switch prints the failing side, then the fixed
side.

Predict first: each row gives the command and the question. Run it, then open the answer, which
names the test that pins the behaviour. `tests/test_demos.py` fails if a demo drifts from the
outcome quoted here.

| Run | Predict | Answer |
|---|---|---|
| `--switch fallback-storm` | The primary is down; the second backend holds 100 requests a second and also serves its own 50 callers. 1000 requests fail over in one instant, then its own 50 callers ask: how many of those 50 are answered with no fallback budget, and with a budget of 50 failovers? | <details><summary>outcome, test</summary>0 of 50 without a budget: the failover drained the 100-request bucket (100 answered, 900 rejected). 50 of 50 with the budget: only 50 failovers got through and none were rejected. Pinned by <code>tests/test_gateway.py::test_unbudgeted_failover_drains_the_second_backend_its_own_callers_need</code>.</details> |
| `--switch retry-amplification` | A backend that is down sits behind a gateway that makes 3 attempts and a client that makes 3: how many calls reach the backend? And when the gateway makes 1? | <details><summary>outcome, test</summary>9 (3 x 3) when both retry; 3 when only the client does. Pinned by <code>tests/test_gateway.py::test_retrying_in_the_gateway_and_in_the_client_multiplies_the_calls_at_the_backend</code>.</details> |
| `--switch quota-per-request` | A tenant has a 1000-token quota and sends requests of 100, 5000 and 100 tokens: how many tokens get through when the quota counts requests, and when it counts tokens? | <details><summary>outcome, test</summary>5200 counted per request (all three pass, the 5000 as "1"); 200 counted in tokens (the 5000-token request is refused for good). Pinned by <code>tests/test_gateway.py::test_a_long_prompt_passes_a_quota_counted_per_request_and_not_one_counted_in_tokens</code>.</details> |
| `--switch unbounded-queue` | 16 requests a second hit a server that does about 12 (batches of 8, 0.66s each) for 60s: what is the p99 latency of the served requests with an unbounded queue, and with the queue bounded at 16? | <details><summary>outcome, test</summary>19.8s unbounded (960 served, none shed, the last answer at 80s); 2.0s bounded (739 served, 221 shed). Pinned by <code>tests/test_gateway.py::test_shedding_serves_fewer_and_holds_p99_where_an_unbounded_queue_lets_it_grow</code>.</details> |
| `--switch oversized-batch` | 10 requests a second, a batch waits at most 5s to fill, a batch of n takes 0.5s + 0.02s x n: what is the p99 latency with batches of up to 64, and up to 8? | <details><summary>outcome, test</summary>6.5s with up to 64 (batches of 39 to 51: the wait for the fill, then 1.4s of work); 1.4s with up to 8 (full in 0.8s, 0.66s of work). Pinned by <code>tests/test_gateway.py::test_an_oversized_batch_makes_every_request_wait_for_the_fill_and_the_whole_batch</code>.</details> |
| `--switch raw-cache-key` | One question is asked three times: "Summarise this text", with a doubled space, and with a newline and a trailing space. How many backend calls with a cache keyed on the raw prompt, and on the normalised prompt? | <details><summary>outcome, test</summary>3 on the raw prompt (every spelling misses); 1 on the normalised prompt. Pinned by <code>tests/test_gateway.py::test_a_cache_key_on_the_raw_prompt_misses_on_whitespace</code>.</details> |
| `--switch dropped-hop` | The primary fails after 0.1s and the second backend answers after 0.4s: how many backend hops does the request's trace show when the gateway records only the first attempt, and when it records every one? | <details><summary>outcome, test</summary>1 (the failed primary only, though the second backend answered at 0.5s); 2 when every attempt is recorded. Pinned by <code>tests/test_gateway.py::test_a_trace_that_drops_the_fallback_hop_shows_one_backend_for_a_two_backend_request</code>.</details> |

`python benchmarks/bench_gateway.py` prints, for Poisson arrivals at three rates, throughput and p50
and p99 latency per maximum batch size; the same overload with the queue bounded at four depths;
and the wall-time cost of `Gateway.handle` on a cache hit and miss. The first two sections are
simulated time, the same on every machine.

## Questions to be able to answer

Why does a fallback hide an outage from one caller and cause one for another? What bounds the load
a failover puts on the second backend, and what does that bound give up? Where should retries
live when a gateway sits between a client and a model provider? Why count a quota in tokens, and
what do you charge before the reply's length is known? What does an unbounded queue do to p99
and to the callers that have already timed out? How does batch size trade throughput against
latency, and what does `max_wait` add? Why does prompt caching on a provider differ from caching
the answer, and what is in a KV cache? What would you need in a trace to answer "why was this
request slow and which backend billed it"?
