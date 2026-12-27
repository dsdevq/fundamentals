"""A consistent-hash ring with virtual nodes, a pluggable hash and a replication factor.

``HashRing.owner(key)`` hashes the key onto a circle and walks clockwise to the first virtual node
point; that point belongs to a physical node. ``owners(key)`` keeps walking to collect
``replicas`` distinct physical nodes. Adding or removing a node moves only the keys next to its
points, about 1/N of them, where ``ModuloSharder`` (in ``faults.py``) moves most.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Iterator

from syslab.sharding.hashing import Hash, md5_hash


class HashRing:
    def __init__(
        self,
        nodes: Iterable[str] = (),
        *,
        vnodes: int = 100,
        replicas: int = 1,
        hash_fn: Hash = md5_hash,
    ) -> None:
        if vnodes < 1:
            raise ValueError("vnodes must be at least 1")
        if replicas < 1:
            raise ValueError("replicas must be at least 1")
        self.vnodes = vnodes
        self.replicas = replicas
        self._hash = hash_fn
        self._nodes: list[str] = []
        self._points: list[int] = []  # sorted ring positions
        self._names: list[str] = []  # _names[i] is the physical node that owns _points[i]
        for node in nodes:
            self.add(node)

    @property
    def nodes(self) -> list[str]:
        return list(self._nodes)

    def add(self, node: str) -> None:
        if node in self._nodes:
            raise ValueError(f"node {node!r} is already on the ring")
        self._nodes.append(node)
        self._rebuild()

    def remove(self, node: str) -> None:
        self._nodes.remove(node)  # ValueError if absent
        self._rebuild()

    def _rebuild(self) -> None:
        # Sorting (point, name) pairs makes a tie between two nodes' points resolve the same way
        # on every ring built from the same nodes, whatever order they were added in.
        pairs = sorted(
            (self._hash(f"{node}#{i}"), node) for node in self._nodes for i in range(self.vnodes)
        )
        self._points = [p for p, _ in pairs]
        self._names = [n for _, n in pairs]

    def _start(self, key: str) -> int:
        # The first point strictly after the key's hash; past the last point the circle wraps to 0.
        return bisect_right(self._points, self._hash(key)) % len(self._points)

    def _walk(self, key: str) -> Iterator[str]:
        """Physical nodes clockwise from the key, each once."""
        start = self._start(key)
        seen: set[str] = set()
        for step in range(len(self._points)):
            name = self._names[(start + step) % len(self._points)]
            if name not in seen:
                seen.add(name)
                yield name

    def owner(self, key: str) -> str:
        if not self._points:
            raise LookupError("the ring has no nodes")
        return self._names[self._start(key)]

    def owners(self, key: str) -> list[str]:
        """The `replicas` distinct physical nodes for `key`, primary first (fewer if the ring has
        fewer nodes)."""
        if not self._points:
            raise LookupError("the ring has no nodes")
        found: list[str] = []
        for name in self._walk(key):
            found.append(name)
            if len(found) == self.replicas:
                break
        return found
