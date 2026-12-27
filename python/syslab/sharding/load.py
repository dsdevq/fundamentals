"""How a sharder spreads and moves keys; the demo and the benchmark share it."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Protocol


class Sharder(Protocol):
    def owner(self, key: str) -> str: ...


def keys(count: int, prefix: str = "user:") -> list[str]:
    return [f"{prefix}{i}" for i in range(count)]


def placement(sharder: Sharder, ks: Iterable[str]) -> dict[str, str]:
    return {k: sharder.owner(k) for k in ks}


def moved(before: dict[str, str], after: dict[str, str]) -> int:
    """Keys whose owner differs between two placements of the same keys."""
    return sum(before[k] != after[k] for k in before)


def load(sharder: Sharder, ks: Iterable[str], nodes: Iterable[str]) -> Counter[str]:
    """Requests per node, every node listed (a node that owns nothing counts 0)."""
    counts: Counter[str] = Counter({n: 0 for n in nodes})
    counts.update(sharder.owner(k) for k in ks)
    return counts


def skew(counts: Counter[str]) -> float:
    """Busiest node's load over the mean load: 1.0 is perfectly even."""
    return max(counts.values()) / (sum(counts.values()) / len(counts))
