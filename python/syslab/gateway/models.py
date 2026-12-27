"""What crosses the gateway: a request, a response, the errors a caller sees, and the trace."""

from __future__ import annotations

from dataclasses import dataclass, field

from syslab.retry import Rejected


@dataclass(frozen=True)
class Request:
    """One completion call. ``max_tokens`` is the most the reply may use.

    ``tokens`` is the estimate the gateway charges a quota before it knows the real count: the
    prompt (a word counts as one token here; a real tokenizer differs) plus ``max_tokens``.
    """

    tenant: str
    prompt: str
    max_tokens: int = 100

    @property
    def prompt_tokens(self) -> int:
        return len(self.prompt.split())

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.max_tokens


@dataclass(frozen=True)
class Response:
    text: str
    backend: str  # the backend that produced it, kept through the cache
    tokens: int  # prompt plus reply tokens the backend billed
    cost: float  # money, at the backend's price per 1000 tokens


class BackendError(ConnectionError):
    """A backend failed the call (a 5xx, a dropped connection); ``retry`` treats it as retryable."""


class QuotaExceeded(Rejected):
    """The tenant's token quota cannot cover the request; ``retry_after`` says when it could."""


class FallbackShed(Rejected):
    """The first backend failed and the fallback budget is spent, so the gateway sheds the request
    instead of sending it on to the next backend."""


@dataclass(frozen=True)
class Span:
    name: str  # "cache", "quota", "backend" or "fallback"
    start: float
    end: float
    status: str  # "hit", "miss", "ok", "error", "rejected" or "shed"
    attrs: tuple[tuple[str, str], ...] = ()


@dataclass
class Trace:
    """The spans one request produced, in the order they started."""

    spans: list[Span] = field(default_factory=list)

    @property
    def hops(self) -> tuple[str, ...]:
        """The backend of every backend attempt, in order (one entry per attempt)."""
        return tuple(dict(s.attrs)["backend"] for s in self.spans if s.name == "backend")

    def render(self) -> str:
        return "\n".join(
            f"  {s.name:<8} {s.start:6.3f}s -> {s.end:6.3f}s {s.status:<8}"
            + "".join(f" {k}={v}" for k, v in s.attrs)
            for s in self.spans
        )


@dataclass(frozen=True)
class Result:
    """What ``Gateway.handle`` returns; it never raises the backends' errors."""

    response: Response | None
    error: Exception | None
    trace: Trace
    elapsed: float  # clock time from the call to the return

    @property
    def ok(self) -> bool:
        return self.error is None

    def unwrap(self) -> Response:
        """The response, or raise the error (how a client layer above sees a failure)."""
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response
