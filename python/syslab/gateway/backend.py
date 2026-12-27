"""A fake model backend: set its latency, error rate, price and rate limit, and nothing leaves the
process. A call advances the shared clock by the latency, so a request's spans and elapsed time
add up; a load test that needs many callers at one instant sets ``latency=0``.
"""

from __future__ import annotations

import random as _random

from syslab.clock import ManualClock
from syslab.gateway.models import BackendError, Request, Response
from syslab.ratelimit import TokenBucket
from syslab.retry import Rejected
from syslab.retry.backoff import Random


class FakeBackend:
    """``error_rate`` is the chance a call fails (1.0 is down; set it any time).
    ``rate_limit`` is a bucket of requests: a call it refuses raises ``Rejected`` (a 429 whose
    ``retry_after`` is the bucket's own). A call that fails or is rejected still takes ``latency``.
    """

    def __init__(
        self,
        name: str,
        clock: ManualClock,
        *,
        latency: float = 0.5,
        error_rate: float = 0.0,
        cost_per_1k: float = 1.0,
        rate_limit: TokenBucket | None = None,
        random: Random | None = None,
    ) -> None:
        self.name = name
        self.latency = latency
        self.error_rate = error_rate
        self.cost_per_1k = cost_per_1k
        self.rate_limit = rate_limit
        self._clock = clock
        self._random = random or _random.Random(0).random
        self.calls = 0  # every call that reached it, answered or not
        self.rejected = 0
        self.failed = 0

    def complete(self, request: Request) -> Response:
        self.calls += 1
        self._clock.advance(self.latency)
        if self.rate_limit is not None and not self.rate_limit.allow():
            self.rejected += 1
            raise Rejected(self.rate_limit.retry_after())
        if self._random() < self.error_rate:
            self.failed += 1
            raise BackendError(f"{self.name} failed")
        tokens = request.prompt_tokens + request.max_tokens
        return Response(
            text=f"[{self.name}] {' '.join(request.prompt.split())[:24]}",
            backend=self.name,
            tokens=tokens,
            cost=tokens / 1000 * self.cost_per_1k,
        )
