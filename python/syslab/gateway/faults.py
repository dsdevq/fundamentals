"""Gateway variants that each carry one plausible bug, overriding exactly one method.

The correct behaviour is in ``Gateway``; the test the README names for each variant fails if the
bug stops biting.
"""

from __future__ import annotations

from syslab.gateway.backend import FakeBackend
from syslab.gateway.gateway import Gateway
from syslab.gateway.models import Request, Trace


class RawKeyGateway(Gateway):
    """Caches on the raw prompt, so the same question with different whitespace is a new key."""

    def _cache_key(self, request: Request) -> tuple[str, str]:
        return request.tenant, request.prompt


class PerRequestQuotaGateway(Gateway):
    """Charges the token quota one per request, whatever the request's size."""

    def _quota_cost(self, request: Request) -> float:
        return 1.0


class DroppedHopGateway(Gateway):
    """Records only the first backend attempt, so a trace never shows the fallback."""

    def _record_attempt(
        self, trace: Trace, hop: int, backend: FakeBackend, start: float, status: str
    ) -> None:
        if hop == 0:
            super()._record_attempt(trace, hop, backend, start, status)
