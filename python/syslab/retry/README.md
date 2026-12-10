# Retry with backoff

`retry(op, policy, clock=..., sleep=..., random=...)` in [`policy.py`](policy.py), the waits in
[`backoff.py`](backoff.py), and the outage load model the demo and benchmark share in
[`outage.py`](outage.py).

## How it works

- One entry point. `retry` calls `op` until it succeeds or the `RetryPolicy` says stop, and returns
  an `Outcome`: the value or the last error, the number of attempts, every wait, the elapsed time
  and why it stopped (`Stop.SUCCEEDED`, `NOT_RETRYABLE`, `MAX_ATTEMPTS`, `DEADLINE`). It never
  raises `op`'s errors and prints nothing; `outcome.unwrap()` re-raises the last error for a caller
  that wants an exception. `KeyboardInterrupt` and other non-`Exception` errors are not caught.
- Time and chance come in as arguments: `clock=` for the deadline (as everywhere in `syslab`),
  `sleep=` for the wait, `random=` for jitter. Tests and the demo pass a `ManualClock`, its
  `advance` as the sleep and a seeded `random.Random(...).random`, so nothing waits for real and
  every run gives the same numbers.
- Backoff before retry number `n` (from 1) is `min(cap, base * factor**(n-1))`.
  `constant(d)` is `factor=1`; `exponential(base, factor, cap)` grows; `full_jitter(...)` draws the
  wait uniformly from `[0, that)`. A cap applies to both; without one the wait grows without bound
  (and an exponent too large for a float becomes `inf` rather than an `OverflowError`).
- Only a retryable error is retried. The default classifier `is_retryable` says yes to
  `ConnectionError`, `TimeoutError` and `Rejected`; anything else fails on the first call.
  Pass `retryable=` to classify your own errors.
- `max_attempts` counts the first call: 3 is one call and two retries.
- `deadline` is the overall budget in seconds from the first call, time spent inside the calls
  included. No attempt starts at or after it: when the next wait would reach it, `retry` returns
  `Stop.DEADLINE` at once instead of sleeping. `None` means no deadline.
- `Rejected(retry_after)` is a dependency saying "not now, come back in `retry_after` seconds"
  (a 429 with `Retry-After`, or `TokenBucket.retry_after()`). With `honour_retry_after=True` (the
  default) the wait is the larger of the backoff and `retry_after`. A `retry_after` of `inf` (the
  bucket's answer for a cost above its capacity) gives up as `NOT_RETRYABLE`.

## Failure modes

| Mode | What happens |
|---|---|
| Retry storm | Callers that failed together (one outage hit them all) and back off by the same formula retry at the same instants: the dependency sees waves, and the first wave meets it the moment it comes back. |
| Retry amplification | Each layer of a call chain retries a failure it got from the layer below, which already retried. 3 layers x 3 attempts is 27 calls at the bottom, during exactly the outage that made them fail. |
| Non-idempotent retry | A timeout does not say whether the call happened. When it did and only the response was lost, the retry applies the side effect a second time (a double charge). |
| No deadline | `max_attempts` bounds calls, not time. With exponential waits the loop keeps calling long after the caller that wanted the answer has timed out and gone. |
| Ignoring `retry_after` | A rejected client that only follows its own backoff calls again before the limiter can say yes: every call in between is rejected load on the thing that is already saturated. |
| Retrying a permanent error | A 400 or a validation error fails the same way every time; retrying it multiplies load and delays the real error. That is what the classifier is for. |
| Clock steps | The deadline reads `clock=`. A wall clock stepped back makes the loop overrun its deadline; the default is monotonic for that reason. |

## Trade-offs

- **Constant vs exponential**: constant keeps steady pressure on a dependency that is down;
  exponential backs off fast, at the price of a long tail (a caller can sit out a long wait after
  the dependency is back). A cap bounds the tail.
- **Jitter**: full jitter spreads callers out and breaks the waves, but makes more calls while the
  dependency is down (early waits are short) and gives each caller an unpredictable delay. Equal
  jitter (half fixed, half random) and decorrelated jitter are the usual middle grounds; not
  implemented here.
- **Max attempts vs deadline**: attempts bound the extra load per caller, a deadline bounds the
  time the caller can afford. A real policy wants both, and the deadline should come from the caller
  (propagated down the chain), not be invented at each layer. A per-attempt timeout, which this lab
  does not model, is a separate thing again.
- **Where to retry**: at one layer, usually the one closest to the user or the one that owns the
  idempotency key. A retry budget (retry at most 10% of calls) or a circuit breaker caps the
  amplification when several layers must retry.
- **Honouring `retry_after`**: the server knows when it can take the call, so its answer beats any
  client formula. Alone it re-synchronises every rejected caller to the same instant (the
  `retry-storm` switch in `ratelimit_demo.py`); add jitter on top of it.
- **Retrying non-idempotent calls**: either do not (classify them as not retryable) or make them
  idempotent: one idempotency key per operation, made before the first attempt and sent on every
  retry, and a server that records the keys it has applied.

## Failure switches

`python demos/retry_demo.py --switch NAME`. Each switch prints the failing side, then the fixed
side.

Predict first: each row gives the command and the question. Run it, then open the answer, which
names the test that pins the behaviour. `tests/test_demos.py` fails if a demo drifts from the
outcome quoted here.

| Run | Predict | Answer |
|---|---|---|
| `--switch retry-storm` | 1000 callers hit a 1s outage at t=0 and back off exponentially from 0.1s, without jitter and then with full jitter: once the dependency is back, how many calls reach it in the busiest 100ms? | <details><summary>outcome, test</summary>No jitter: all 1000 in one 100ms, the same wave that hit it at every retry. Full jitter: at most 163 in any 100ms. Pinned by <code>tests/test_retry.py::test_without_jitter_callers_synchronised_by_an_outage_return_in_one_wave</code>.</details> |
| `--switch amplification` | A dependency that is down sits under 3 layers that each make 3 attempts: how many calls reach it? And when only the top layer retries? | <details><summary>outcome, test</summary>27 (3 x 3 x 3) when every layer retries; 3 when only the top layer does. Pinned by <code>tests/test_retry.py::test_retrying_at_every_layer_multiplies_the_calls_at_the_bottom</code>.</details> |
| `--switch non-idempotent` | A charge succeeds but its response is lost, so the client retries: how many times is the card charged without an idempotency key, and with one? | <details><summary>outcome, test</summary>Twice without a key; once with one key per payment, because the server answers the retry from its record. Pinned by <code>tests/test_retry.py::test_retrying_a_non_idempotent_call_whose_response_was_lost_applies_it_twice</code>.</details> |
| `--switch no-deadline` | The caller times out at 1s; the dependency stays down; 8 attempts backing off from 0.1s: how many calls happen after the caller left, with no deadline and with a 1s deadline? | <details><summary>outcome, test</summary>No deadline: 4 of 8 calls (at 1.5, 3.1, 6.3 and 12.7s) for nobody. A 1s deadline: 0, and the loop stops at 0.7s. Pinned by <code>tests/test_retry.py::test_without_a_deadline_the_retry_loop_outlives_its_caller</code>.</details> |
| `--switch ignore-retry-after` | A drained limiter (1 token, 1/s) answers `retry_after=1.0`; the client's own backoff is a constant 0.125s: how many rejected calls before it gets in, ignoring `retry_after` and honouring it? | <details><summary>outcome, test</summary>8 rejected calls when it ignores it, 1 when it honours it; both get in at t=1.0s. Pinned by <code>tests/test_retry.py::test_ignoring_retry_after_hammers_the_limiter_where_honouring_it_waits_once</code>.</details> |

`python benchmarks/bench_retry.py` prints, per backoff policy, what 1000 callers do to a dependency
that is down for 5s: calls during the outage, the busiest second of retries, the busiest 100ms
after it comes back, how many callers got through and when the last one did. Simulated time, so
the rows are the same on every machine.

## Questions to be able to answer

Why does exponential backoff without jitter still produce a retry storm? Which layer of a call
chain should retry, and how would you stop the others? How do you make a payment call safe to
retry? Why is a deadline better passed down from the caller than set at each layer? When should a
client wait for `Retry-After` and when is that itself a storm? Which errors are retryable: a 503, a
429, a 400, a connection reset after the request was sent? Why does capped full jitter with a
fixed attempt count leave some callers failing a long outage (see the benchmark), and what would
you change?
