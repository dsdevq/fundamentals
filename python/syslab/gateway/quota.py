"""Per-tenant quota in tokens: one ``TokenBucket`` per tenant, each call charged its token cost."""

from __future__ import annotations

from syslab.clock import Clock, monotonic
from syslab.ratelimit import TokenBucket


class TenantQuotas:
    """Each tenant gets a bucket of ``capacity`` tokens, refilled at ``refill_rate`` a second.
    A tenant's first request creates its bucket, full, as ``TokenBucket`` starts.
    """

    def __init__(self, capacity: float, refill_rate: float, clock: Clock = monotonic) -> None:
        self._capacity = capacity
        self._refill_rate = refill_rate
        self._clock = clock
        self._buckets: dict[str, TokenBucket] = {}

    def bucket(self, tenant: str) -> TokenBucket:
        if tenant not in self._buckets:
            self._buckets[tenant] = TokenBucket(self._capacity, self._refill_rate, self._clock)
        return self._buckets[tenant]

    def allow(self, tenant: str, cost: float) -> bool:
        return self.bucket(tenant).allow(cost)

    def retry_after(self, tenant: str, cost: float) -> float:
        return self.bucket(tenant).retry_after(cost)
