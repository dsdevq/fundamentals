"""Flip a failure switch on the LLM gateway and watch what happens.

Each switch runs the failing side, then the fixed side, one line each.

python demos/gateway_demo.py --switch fallback-storm
python demos/gateway_demo.py --switch retry-amplification
python demos/gateway_demo.py --switch quota-per-request
python demos/gateway_demo.py --switch unbounded-queue
python demos/gateway_demo.py --switch oversized-batch
python demos/gateway_demo.py --switch raw-cache-key
python demos/gateway_demo.py --switch dropped-hop
"""

from __future__ import annotations

import argparse
import contextlib
from collections.abc import Callable, Sequence

from syslab.cache import LRUCache
from syslab.clock import ManualClock
from syslab.gateway import (
    FakeBackend,
    Gateway,
    Request,
    TenantQuotas,
    evenly,
    simulate,
)
from syslab.gateway.faults import DroppedHopGateway, PerRequestQuotaGateway, RawKeyGateway
from syslab.ratelimit import TokenBucket
from syslab.retry import RetryPolicy, constant, retry

OVERLOAD_RATE = 16  # requests a second; a server taking batches of 8 serves about 12


def fallback_storm(clients: int = 1000, own_asks: int = 50) -> tuple[int, int]:
    """The primary is down and the second backend holds 100 requests a second, shared with its own
    callers. 1000 requests fail over at one instant, then its own 50 callers ask. Returns how many
    of those 50 get an answer (no fallback budget, a budget of 50 failovers)."""

    def own_served(name: str, budget: TokenBucket | None) -> int:
        clock = ManualClock()
        primary = FakeBackend("primary", clock, latency=0, error_rate=1.0, cost_per_1k=1.0)
        capacity = TokenBucket(100, 100, clock)
        second = FakeBackend("second", clock, latency=0, cost_per_1k=2.0, rate_limit=capacity)
        gateway = Gateway([primary, second], clock=clock, fallback_budget=budget)
        results = [gateway.handle(Request("t", f"question {i}")) for i in range(clients)]
        served = sum(r.ok for r in results)
        rejected = second.rejected
        own = 0
        for i in range(own_asks):
            with contextlib.suppress(Exception):
                second.complete(Request("own", f"own {i}"))
                own += 1
        print(
            f"{name:<22} {clients} fail over at once: {served} answered, "
            f"{rejected} calls rejected by the second backend; "
            f"its own {own_asks} callers: {own} answered"
        )
        return own

    return (
        own_served("no fallback budget", None),
        own_served("fallback budget 50", TokenBucket(50, 10, ManualClock())),
    )


def retry_amplification(attempts: int = 3) -> tuple[int, int]:
    """A backend that is down, behind a gateway and a client that each make 3 attempts. Returns
    the calls that reach the backend (both layers retry, only the client retries)."""

    def reaches_backend(name: str, gateway_attempts: int) -> int:
        clock = ManualClock()
        backend = FakeBackend("only", clock, latency=0, error_rate=1.0)
        policy = RetryPolicy(constant(0.1), max_attempts=gateway_attempts)
        gateway = Gateway([backend], clock=clock, policy=policy)
        request = Request("t", "hello")
        retry(
            lambda: gateway.handle(request).unwrap(),
            RetryPolicy(constant(0.1), max_attempts=attempts),
            clock=clock,
            sleep=clock.advance,
        )
        print(f"{name:<34} -> {backend.calls} calls reach the backend")
        return backend.calls

    return (
        reaches_backend(f"gateway x{attempts}, client x{attempts}", attempts),
        reaches_backend(f"gateway x1, client x{attempts}", 1),
    )


def quota_per_request() -> tuple[int, int]:
    """A tenant with a 1000-token quota sends a short prompt, a 5000-token one, a short one.
    Returns the tokens let through (quota counted per request, counted in tokens)."""

    def admitted(name: str, gateway_class: type[Gateway]) -> int:
        clock = ManualClock()
        backend = FakeBackend("only", clock, latency=0)
        gateway = gateway_class([backend], clock=clock, quotas=TenantQuotas(1000, 10, clock))
        sent = [
            Request("acme", "hi there", max_tokens=98),
            Request("acme", "long " * 4900, max_tokens=100),
            Request("acme", "hi again", max_tokens=98),
        ]
        results = [gateway.handle(r) for r in sent]
        tokens = sum(r.tokens for r, res in zip(sent, results, strict=True) if res.ok)
        print(
            f"{name:<24} quota 1000 tokens; request sizes {[r.tokens for r in sent]} "
            f"-> let through {[res.ok for res in results]} = {tokens} tokens"
        )
        return tokens

    return (
        admitted("counted per request", PerRequestQuotaGateway),
        admitted("counted in tokens", Gateway),
    )


def unbounded_queue() -> tuple[float, float]:
    """16 requests a second against a server that does about 12, for 60s. Returns p99 latency in
    seconds of the served requests (unbounded queue, queue bounded at 16 with load shedding)."""

    def p99(name: str, max_queue: int | None) -> float:
        run = simulate(evenly(OVERLOAD_RATE, 60), max_batch=8, max_wait=0.2, max_queue=max_queue)
        print(
            f"{name:<22} {len(run.latencies)} served, {run.shed} shed, "
            f"p99 latency {run.percentile(99):.1f}s, drained at {run.finished_at:.0f}s"
        )
        return run.percentile(99)

    return p99("unbounded queue", None), p99("queue bounded at 16", 16)


def oversized_batch() -> tuple[float, float]:
    """10 requests a second, a batch waits at most 5s to fill. Returns p99 latency in seconds
    (batches of up to 64, batches of up to 8)."""

    def p99(name: str, max_batch: int) -> float:
        run = simulate(evenly(10, 60), max_batch=max_batch, max_wait=5.0)
        print(
            f"{name:<20} p99 latency {run.percentile(99):.1f}s, "
            f"batches of {min(run.batches)} to {max(run.batches)}, "
            f"{run.throughput:.1f} served/s"
        )
        return run.percentile(99)

    return p99("batches of up to 64", 64), p99("batches of up to 8", 8)


def raw_cache_key() -> tuple[int, int]:
    """The same question asked three times with different whitespace. Returns the backend calls
    (cache keyed on the raw prompt, on the whitespace-normalised prompt)."""

    def calls(name: str, gateway_class: type[Gateway]) -> int:
        clock = ManualClock()
        backend = FakeBackend("only", clock, latency=0)
        gateway = gateway_class([backend], clock=clock, cache=LRUCache(100, clock=clock))
        for prompt in ("Summarise this text", "Summarise  this text", "Summarise this\ntext "):
            gateway.handle(Request("acme", prompt))
        print(f"{name:<28} 3 spellings of one question -> {backend.calls} backend call(s)")
        return backend.calls

    return calls("cache key = raw prompt", RawKeyGateway), calls("cache key = normalised", Gateway)


def dropped_hop() -> tuple[int, int]:
    """The primary is down and the second backend answers. Returns the backend hops the trace
    shows for that one request (trace drops the fallback, trace keeps it)."""

    def hops(name: str, gateway_class: type[Gateway]) -> int:
        clock = ManualClock()
        primary = FakeBackend("primary", clock, latency=0.1, error_rate=1.0, cost_per_1k=1.0)
        second = FakeBackend("second", clock, latency=0.4, cost_per_1k=2.0)
        result = gateway_class([primary, second], clock=clock).handle(Request("acme", "hello"))
        assert result.response is not None
        print(
            f"{name:<22} answered by {result.response.backend} after {result.elapsed:.1f}s; "
            f"trace shows {len(result.trace.hops)} backend hop(s):"
        )
        print(result.trace.render())
        return len(result.trace.hops)

    return hops("trace drops the fallback", DroppedHopGateway), hops("trace keeps it", Gateway)


SWITCHES: dict[str, Callable[[], tuple[float, float]]] = {
    "fallback-storm": fallback_storm,
    "retry-amplification": retry_amplification,
    "quota-per-request": quota_per_request,
    "unbounded-queue": unbounded_queue,
    "oversized-batch": oversized_batch,
    "raw-cache-key": raw_cache_key,
    "dropped-hop": dropped_hop,
}


def main(argv: Sequence[str] | None = None) -> tuple[float, float]:
    """Run one switch; return (failing side, fixed side) so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--switch", required=True, choices=list(SWITCHES))
    a = ap.parse_args(argv)
    return SWITCHES[a.switch]()


if __name__ == "__main__":
    main()
