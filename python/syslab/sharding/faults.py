"""Failure-injection variants of sharding. Each one is a single-method bug.

They exist so you can flip a switch and watch a plausible-looking bug hurt (see the tests and
``demos/sharding_demo.py``). Do not use them for anything else. The other failures need no class:
a ring without virtual nodes is ``HashRing(vnodes=1)``, and a hot key is a workload.
"""

from __future__ import annotations

from collections.abc import Iterable

from syslab.sharding.hashing import Hash, md5_hash
from syslab.sharding.ring import HashRing


class ModuloSharder:
    """`nodes[hash(key) % len(nodes)]`: even load, but the divisor changes with the node count, so
    adding one node to N moves about N/(N+1) of the keys."""

    def __init__(self, nodes: Iterable[str] = (), *, hash_fn: Hash = md5_hash) -> None:
        self._nodes = list(nodes)
        self._hash = hash_fn

    @property
    def nodes(self) -> list[str]:
        return list(self._nodes)

    def add(self, node: str) -> None:
        self._nodes.append(node)

    def remove(self, node: str) -> None:
        self._nodes.remove(node)

    def owner(self, key: str) -> str:
        return self._nodes[self._hash(key) % len(self._nodes)]


class VnodeReplicaRing(HashRing):
    """Replicas are the next `replicas` virtual-node points clockwise, not the next distinct
    physical nodes. With many points per node, neighbouring points often belong to one node, so a
    key's "replicas" can all sit on one machine."""

    def owners(self, key: str) -> list[str]:
        start = self._start(key)
        count = min(self.replicas, len(self._points))
        return [self._names[(start + i) % len(self._points)] for i in range(count)]
