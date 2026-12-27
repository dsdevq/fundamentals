import random

import pytest

from syslab.cache import LRUCache
from syslab.clock import ManualClock
from syslab.gateway import (
    BackendError,
    BatchCost,
    FakeBackend,
    FallbackShed,
    Gateway,
    QuotaExceeded,
    Request,
    ServingQueue,
    TenantQuotas,
    evenly,
    poisson,
    simulate,
)
from syslab.gateway.faults import DroppedHopGateway, PerRequestQuotaGateway, RawKeyGateway
from syslab.ratelimit import TokenBucket
from syslab.retry import Rejected, RetryPolicy, constant, retry


def request(prompt: str = "hello there", tenant: str = "acme", max_tokens: int = 100) -> Request:
    return Request(tenant, prompt, max_tokens)


# Backends


def test_backend_call_takes_its_latency_and_bills_tokens_at_its_price() -> None:
    clock = ManualClock()
    backend = FakeBackend("b", clock, latency=0.25, cost_per_1k=2.0)
    response = backend.complete(request("one two three", max_tokens=997))
    assert clock() == 0.25
    assert (response.tokens, response.cost) == (1000, 2.0)


def test_backend_error_rate_one_always_fails_and_zero_never_does() -> None:
    clock = ManualClock()
    down = FakeBackend("down", clock, error_rate=1.0)
    up = FakeBackend("up", clock, error_rate=0.0)
    with pytest.raises(BackendError):
        down.complete(request())
    up.complete(request())
    assert (down.failed, up.failed) == (1, 0)


def test_backend_rate_limit_answers_429_with_the_buckets_retry_after() -> None:
    clock = ManualClock()
    backend = FakeBackend("b", clock, latency=0, rate_limit=TokenBucket(1, 0.5, clock))
    backend.complete(request())
    with pytest.raises(Rejected) as rejected:
        backend.complete(request())
    assert rejected.value.retry_after == 2.0


# Routing and fallback


def pair(clock: ManualClock) -> tuple[FakeBackend, FakeBackend]:
    cheap_slow = FakeBackend("cheap", clock, latency=1.0, cost_per_1k=1.0)
    dear_fast = FakeBackend("fast", clock, latency=0.1, cost_per_1k=5.0)
    return cheap_slow, dear_fast


def test_route_by_cost_picks_the_cheapest_backend_first() -> None:
    clock = ManualClock()
    result = Gateway(list(pair(clock)), clock=clock, route="cost").handle(request())
    assert result.unwrap().backend == "cheap"


def test_route_by_latency_picks_the_fastest_backend_first() -> None:
    clock = ManualClock()
    result = Gateway(list(pair(clock)), clock=clock, route="latency").handle(request())
    assert result.unwrap().backend == "fast"


def test_an_error_from_the_first_backend_falls_back_to_the_second() -> None:
    clock = ManualClock()
    cheap, fast = pair(clock)
    cheap.error_rate = 1.0
    result = Gateway([cheap, fast], clock=clock).handle(request())
    assert result.unwrap().backend == "fast"
    assert (cheap.calls, fast.calls) == (1, 1)


def test_a_429_from_the_first_backend_falls_back_without_waiting_for_retry_after() -> None:
    clock = ManualClock()
    cheap, fast = pair(clock)
    cheap.rate_limit = TokenBucket(0, 0.001, clock)  # refuses, says come back in 1000s
    result = Gateway([cheap, fast], clock=clock).handle(request())
    assert result.unwrap().backend == "fast"
    assert result.elapsed == pytest.approx(1.0 + 0.1)  # one call each, no wait between


def test_when_every_backend_fails_the_result_carries_the_last_error() -> None:
    clock = ManualClock()
    cheap, fast = pair(clock)
    cheap.error_rate = fast.error_rate = 1.0
    result = Gateway([cheap, fast], clock=clock).handle(request())
    assert not result.ok
    with pytest.raises(BackendError):
        result.unwrap()


def test_a_gateway_needs_a_backend() -> None:
    with pytest.raises(ValueError):
        Gateway([], clock=ManualClock())


# Quota


def test_quota_charges_the_estimated_tokens_and_refuses_what_it_cannot_cover() -> None:
    clock = ManualClock()
    backend = FakeBackend("b", clock, latency=0)
    gateway = Gateway([backend], clock=clock, quotas=TenantQuotas(1000, 100, clock))
    assert gateway.handle(request("a b", max_tokens=598)).ok  # 600 tokens
    refused = gateway.handle(request("a b", max_tokens=598))  # 600 more, 400 left
    assert isinstance(refused.error, QuotaExceeded)
    assert refused.error.retry_after == pytest.approx(2.0)  # 200 missing at 100/s
    assert backend.calls == 1


def test_quotas_are_per_tenant() -> None:
    clock = ManualClock()
    gateway = Gateway(
        [FakeBackend("b", clock, latency=0)], clock=clock, quotas=TenantQuotas(100, 1, clock)
    )
    assert gateway.handle(request(tenant="a", max_tokens=98)).ok
    assert not gateway.handle(request(tenant="a", max_tokens=98)).ok
    assert gateway.handle(request(tenant="b", max_tokens=98)).ok


def test_a_request_bigger_than_the_whole_quota_is_never_retried() -> None:
    clock = ManualClock()
    gateway = Gateway(
        [FakeBackend("b", clock, latency=0)], clock=clock, quotas=TenantQuotas(100, 1, clock)
    )
    outcome = retry(
        lambda: gateway.handle(request(max_tokens=500)).unwrap(),
        RetryPolicy(constant(0.1), max_attempts=5),
        clock=clock,
        sleep=clock.advance,
    )
    assert outcome.attempts == 1  # retry_after is inf: it can never fit


def test_a_long_prompt_passes_a_quota_counted_per_request_and_not_one_counted_in_tokens() -> None:
    def admitted(gateway_class: type[Gateway]) -> list[bool]:
        clock = ManualClock()
        gateway = gateway_class(
            [FakeBackend("b", clock, latency=0)], clock=clock, quotas=TenantQuotas(1000, 10, clock)
        )
        sizes = [("hi there", 98), ("long " * 4900, 100), ("hi again", 98)]
        return [gateway.handle(request(p, max_tokens=m)).ok for p, m in sizes]

    assert admitted(PerRequestQuotaGateway) == [True, True, True]
    assert admitted(Gateway) == [True, False, True]


# Fallback storm


def test_unbudgeted_failover_drains_the_second_backend_its_own_callers_need() -> None:
    def own_callers_served(budget: TokenBucket | None) -> int:
        clock = ManualClock()
        primary = FakeBackend("primary", clock, latency=0, error_rate=1.0, cost_per_1k=1.0)
        second = FakeBackend(
            "second", clock, latency=0, cost_per_1k=2.0, rate_limit=TokenBucket(100, 100, clock)
        )
        gateway = Gateway([primary, second], clock=clock, fallback_budget=budget)
        for i in range(1000):
            gateway.handle(request(f"q{i}"))
        served = 0
        for i in range(50):
            try:
                second.complete(request(f"own{i}", tenant="own"))
                served += 1
            except Rejected:
                pass
        return served

    assert own_callers_served(None) == 0
    assert own_callers_served(TokenBucket(50, 10, ManualClock())) == 50


def test_a_spent_fallback_budget_sheds_with_the_time_it_refills() -> None:
    clock = ManualClock()
    primary = FakeBackend("primary", clock, latency=0, error_rate=1.0, cost_per_1k=1.0)
    second = FakeBackend("second", clock, latency=0, cost_per_1k=2.0)
    gateway = Gateway([primary, second], clock=clock, fallback_budget=TokenBucket(1, 0.5, clock))
    assert gateway.handle(request("a")).ok
    shed = gateway.handle(request("b"))
    assert isinstance(shed.error, FallbackShed)
    assert shed.error.retry_after == 2.0
    assert second.calls == 1


# Retry amplification


def test_retrying_in_the_gateway_and_in_the_client_multiplies_the_calls_at_the_backend() -> None:
    def backend_calls(gateway_attempts: int) -> int:
        clock = ManualClock()
        backend = FakeBackend("only", clock, latency=0, error_rate=1.0)
        gateway = Gateway(
            [backend], clock=clock, policy=RetryPolicy(constant(0.1), max_attempts=gateway_attempts)
        )
        retry(
            lambda: gateway.handle(request()).unwrap(),
            RetryPolicy(constant(0.1), max_attempts=3),
            clock=clock,
            sleep=clock.advance,
        )
        return backend.calls

    assert backend_calls(3) == 9
    assert backend_calls(1) == 3


# Cache


def test_a_repeated_question_is_answered_from_the_cache_without_a_backend_call() -> None:
    clock = ManualClock()
    backend = FakeBackend("b", clock)
    gateway = Gateway([backend], clock=clock, cache=LRUCache(10, clock=clock))
    first = gateway.handle(request())
    second = gateway.handle(request())
    assert (backend.calls, second.response, second.elapsed) == (1, first.response, 0.0)


def test_one_tenants_cached_answer_is_not_served_to_another() -> None:
    clock = ManualClock()
    backend = FakeBackend("b", clock, latency=0)
    gateway = Gateway([backend], clock=clock, cache=LRUCache(10, clock=clock))
    gateway.handle(request(tenant="a"))
    gateway.handle(request(tenant="b"))
    assert backend.calls == 2


def test_a_cache_key_on_the_raw_prompt_misses_on_whitespace() -> None:
    def backend_calls(gateway_class: type[Gateway]) -> int:
        clock = ManualClock()
        backend = FakeBackend("b", clock, latency=0)
        gateway = gateway_class([backend], clock=clock, cache=LRUCache(10, clock=clock))
        for prompt in ("Summarise this text", "Summarise  this text", "Summarise this\ntext "):
            gateway.handle(request(prompt))
        return backend.calls

    assert backend_calls(RawKeyGateway) == 3
    assert backend_calls(Gateway) == 1


def test_a_failed_call_is_not_cached() -> None:
    clock = ManualClock()
    backend = FakeBackend("b", clock, latency=0, error_rate=1.0)
    gateway = Gateway([backend], clock=clock, cache=LRUCache(10, clock=clock))
    gateway.handle(request())
    backend.error_rate = 0.0
    assert gateway.handle(request()).ok
    assert backend.calls == 2


# Trace


def test_a_trace_names_every_step_with_the_times_the_clock_gave_it() -> None:
    clock = ManualClock(10.0)
    cheap, fast = pair(clock)
    cheap.error_rate = 1.0
    gateway = Gateway(
        [cheap, fast],
        clock=clock,
        cache=LRUCache(10, clock=clock),
        quotas=TenantQuotas(1000, 1, clock),
    )
    result = gateway.handle(request())
    got = [(s.name, s.start, s.end, s.status) for s in result.trace.spans]
    assert got == [
        ("cache", 10.0, 10.0, "miss"),
        ("backend", 10.0, 11.0, "error"),
        ("backend", 11.0, 11.1, "ok"),
    ]
    assert result.trace.hops == ("cheap", "fast")


def test_a_trace_that_drops_the_fallback_hop_shows_one_backend_for_a_two_backend_request() -> None:
    def hops(gateway_class: type[Gateway]) -> tuple[str, ...]:
        clock = ManualClock()
        cheap, fast = pair(clock)
        cheap.error_rate = 1.0
        return gateway_class([cheap, fast], clock=clock).handle(request()).trace.hops

    assert hops(DroppedHopGateway) == ("cheap",)
    assert hops(Gateway) == ("cheap", "fast")


# Batching and shedding


def test_a_batch_costs_its_setup_once_plus_each_item() -> None:
    assert BatchCost(0.5, 0.02)(8) == pytest.approx(0.66)


def test_a_batch_starts_when_full_or_when_the_oldest_has_waited_max_wait() -> None:
    run = simulate([0.0, 0.1, 5.0], max_batch=2, max_wait=1.0, cost=BatchCost(1.0, 0.0))
    # batch of 2 is full at 0.1, runs to 1.1; the third waits max_wait and runs alone
    assert run.batches == (2, 1)
    assert run.latencies == pytest.approx((1.1, 1.0, 2.0))


def test_a_full_queue_sheds_the_next_request_at_once() -> None:
    clock = ManualClock()
    queue = ServingQueue(clock, max_batch=4, max_wait=10.0, max_queue=2)
    assert [queue.submit() for _ in range(3)] == [True, True, False]
    assert (queue.depth, queue.shed) == (2, 1)


def test_shedding_serves_fewer_and_holds_p99_where_an_unbounded_queue_lets_it_grow() -> None:
    arrivals = evenly(16, 60)  # the server takes about 12 a second in batches of 8
    unbounded = simulate(arrivals, max_batch=8, max_wait=0.2)
    bounded = simulate(arrivals, max_batch=8, max_wait=0.2, max_queue=16)
    assert unbounded.shed == 0 and bounded.shed > 0
    assert unbounded.percentile(99) > 10 * bounded.percentile(99)
    assert bounded.percentile(99) < 3.0


def test_an_oversized_batch_makes_every_request_wait_for_the_fill_and_the_whole_batch() -> None:
    arrivals = evenly(10, 60)
    big = simulate(arrivals, max_batch=64, max_wait=5.0)
    small = simulate(arrivals, max_batch=8, max_wait=5.0)
    assert big.percentile(99) > 4 * small.percentile(99)


def test_batching_lifts_throughput_where_one_at_a_time_cannot_keep_up() -> None:
    arrivals = poisson(8, 60, random.Random(7))
    single = simulate(arrivals, max_batch=1, max_wait=0.0)
    batched = simulate(arrivals, max_batch=8, max_wait=0.2)
    assert batched.percentile(99) < single.percentile(99) / 5


def test_poisson_arrivals_are_the_same_for_the_same_seed() -> None:
    assert poisson(5, 10, random.Random(3)) == poisson(5, 10, random.Random(3))
