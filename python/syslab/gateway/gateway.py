"""The request path: cache, tenant quota, then the backends in routing order with fallback.

``handle`` never raises a backend's error; the ``Result`` carries it and a ``Trace`` of every step.
Retry, the token bucket and the cache are the lab's own, used unchanged. Four methods are the
places a plausible bug lives (``_cache_key``, ``_quota_cost``, ``_record_attempt``); ``faults.py``
overrides exactly one of them per variant.
"""

from __future__ import annotations

import random as _random
from collections.abc import Sequence
from functools import partial
from typing import Literal

from syslab.cache import LRUCache
from syslab.clock import ManualClock
from syslab.gateway.backend import FakeBackend
from syslab.gateway.models import (
    FallbackShed,
    QuotaExceeded,
    Request,
    Response,
    Result,
    Span,
    Trace,
)
from syslab.gateway.quota import TenantQuotas
from syslab.ratelimit import TokenBucket
from syslab.retry import RetryPolicy, constant, retry
from syslab.retry.backoff import Random

Route = Literal["cost", "latency"]

# One try per backend: the next backend is the retry. A caller that wants more passes a policy.
DEFAULT_POLICY = RetryPolicy(constant(0.05), max_attempts=1)


class Gateway:
    """``route`` orders the backends once: ``"cost"`` cheapest first, ``"latency"`` fastest first.
    The first is the primary; each later one is tried only when the one before it fails or answers
    429. ``cache`` holds answers by ``_cache_key``; ``quotas`` charges the tenant before any
    backend is called; ``fallback_budget`` is a bucket every fallback hop spends one token of.
    """

    def __init__(
        self,
        backends: Sequence[FakeBackend],
        *,
        clock: ManualClock,
        route: Route = "cost",
        quotas: TenantQuotas | None = None,
        cache: LRUCache[tuple[str, str], Response] | None = None,
        policy: RetryPolicy = DEFAULT_POLICY,
        fallback_budget: TokenBucket | None = None,
        random: Random | None = None,
    ) -> None:
        if not backends:
            raise ValueError("a gateway needs at least one backend")
        key = (lambda b: b.cost_per_1k) if route == "cost" else (lambda b: b.latency)
        self.backends = sorted(backends, key=key)
        self._clock = clock
        self._quotas = quotas
        self._cache = cache
        self._policy = policy
        self._budget = fallback_budget
        self._random = random or _random.Random(0).random

    def handle(self, request: Request) -> Result:
        trace = Trace()
        start = self._clock()

        def done(response: Response | None, error: Exception | None) -> Result:
            return Result(response, error, trace, self._clock() - start)

        key = self._cache_key(request)
        if self._cache is not None:
            hit = self._cache.get(key)
            trace.spans.append(Span("cache", start, start, "hit" if hit else "miss"))
            if hit is not None:
                return done(hit, None)

        if self._quotas is not None:
            cost = self._quota_cost(request)
            now = self._clock()
            if not self._quotas.allow(request.tenant, cost):
                trace.spans.append(Span("quota", now, now, "rejected", (("cost", str(cost)),)))
                return done(None, QuotaExceeded(self._quotas.retry_after(request.tenant, cost)))

        error: Exception | None = None
        for hop, backend in enumerate(self.backends):
            if hop > 0 and self._budget is not None and not self._budget.allow():
                now = self._clock()
                trace.spans.append(Span("fallback", now, now, "shed"))
                return done(None, FallbackShed(self._budget.retry_after()))
            outcome = retry(
                partial(self._attempt, trace, hop, backend, request),
                self._policy,
                clock=self._clock,
                sleep=self._clock.advance,
                random=self._random,
            )
            if outcome.value is not None:
                if self._cache is not None:
                    self._cache.put(key, outcome.value)
                return done(outcome.value, None)
            error = outcome.error
        return done(None, error)

    def _attempt(self, trace: Trace, hop: int, backend: FakeBackend, request: Request) -> Response:
        start = self._clock()
        try:
            response = backend.complete(request)
        except Exception as error:
            status = "rejected" if getattr(error, "retry_after", None) is not None else "error"
            self._record_attempt(trace, hop, backend, start, status)
            raise
        self._record_attempt(trace, hop, backend, start, "ok")
        return response

    # -- the three places a bug lives (see faults.py) ---------------------------------------

    def _cache_key(self, request: Request) -> tuple[str, str]:
        """Whitespace is not part of the question, so runs of it collapse to one space."""
        return request.tenant, " ".join(request.prompt.split())

    def _quota_cost(self, request: Request) -> float:
        """The quota counts tokens, so a long prompt costs more than a short one."""
        return request.tokens

    def _record_attempt(
        self, trace: Trace, hop: int, backend: FakeBackend, start: float, status: str
    ) -> None:
        trace.spans.append(
            Span("backend", start, self._clock(), status, (("backend", backend.name),))
        )
