"""Flip a failure switch on consistent hashing and watch what happens.

Each switch runs the failing side, then the fixed side, one line each.

python demos/sharding_demo.py --switch modulo
python demos/sharding_demo.py --switch no-vnodes
python demos/sharding_demo.py --switch remove-node
python demos/sharding_demo.py --switch hot-key
python demos/sharding_demo.py --switch vnode-replicas
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Sequence

from syslab.sharding import HashRing
from syslab.sharding.faults import ModuloSharder, VnodeReplicaRing
from syslab.sharding.load import keys, load, moved, placement, skew

KEYS = keys(10_000)
NODES = [f"n{i}" for i in range(5)]
HOT_SALTS = 8


def modulo() -> tuple[int, int]:
    """4 nodes, then a 5th joins. Returns the keys moved of 10000 (modulo, ring)."""
    four = NODES[:4]

    def join(name: str, sharder: ModuloSharder | HashRing) -> int:
        before = placement(sharder, KEYS)
        sharder.add(NODES[4])
        n = moved(before, placement(sharder, KEYS))
        print(f"{name:<22} a 5th node joins 4: {n} of {len(KEYS)} keys move")
        return n

    return join("modulo hashing", ModuloSharder(four)), join("hash ring", HashRing(four))


def no_vnodes() -> tuple[float, float]:
    """5 nodes, 10000 keys. Returns the busiest node's load over the mean (1 point, 200)."""

    def spread(name: str, vnodes: int) -> float:
        counts = load(HashRing(NODES, vnodes=vnodes), KEYS, NODES)
        ratio = skew(counts)
        print(
            f"{name:<22} keys per node {sorted(counts.values())}: busiest is {ratio:.2f}x the mean"
        )
        return ratio

    return spread("1 point per node", 1), spread("200 points per node", 200)


def remove_node() -> tuple[int, int]:
    """One node leaves a ring of 5. Returns how many surviving nodes take over its keys."""

    def heirs(name: str, vnodes: int) -> int:
        ring = HashRing(NODES, vnodes=vnodes)
        before = placement(ring, KEYS)
        ring.remove("n2")
        after = placement(ring, KEYS)
        took = Counter(after[k] for k in KEYS if before[k] == "n2")
        split = dict(sorted(took.items()))
        print(f"{name:<22} n2 leaves: its {sum(took.values())} keys go to {split}")
        return len(took)

    return heirs("1 point per node", 1), heirs("200 points per node", 200)


def hot_key() -> tuple[float, float]:
    """5000 of 10000 requests ask for one key. Returns the busiest node's share of requests
    (the key as is, the key split over 8 salted copies)."""
    cold = keys(5_000, "cold:")
    ring = HashRing(NODES, vnodes=200)

    def share(name: str, requests: list[str]) -> float:
        counts = load(ring, requests, NODES)
        top = max(counts.values()) / len(requests)
        print(f"{name:<22} busiest node takes {top:.0%} of {len(requests)} requests")
        return top

    plain = cold + ["hot"] * 5_000
    salted = cold + [f"hot#{i % HOT_SALTS}" for i in range(5_000)]
    return share("one hot key", plain), share(f"hot key in {HOT_SALTS} copies", salted)


def vnode_replicas() -> tuple[int, int]:
    """5 nodes, 3 replicas. Returns the keys of 10000 whose replicas are on fewer than 3 distinct
    machines (replicas by virtual node, by physical node)."""

    def short(name: str, ring: HashRing) -> int:
        n = sum(len(set(ring.owners(k))) < 3 for k in KEYS)
        print(f"{name:<22} {n} of {len(KEYS)} keys have their 3 replicas on fewer than 3 machines")
        return n

    return (
        short("replicas by vnode", VnodeReplicaRing(NODES, replicas=3)),
        short("replicas by node", HashRing(NODES, replicas=3)),
    )


SWITCHES: dict[str, Callable[[], tuple[int, int] | tuple[float, float]]] = {
    "modulo": modulo,
    "no-vnodes": no_vnodes,
    "remove-node": remove_node,
    "hot-key": hot_key,
    "vnode-replicas": vnode_replicas,
}


def main(argv: Sequence[str] | None = None) -> tuple[int, int] | tuple[float, float]:
    """Run one switch; return (failing side, fixed side) so tests/test_demos.py can check it."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--switch", required=True, choices=list(SWITCHES))
    a = ap.parse_args(argv)
    return SWITCHES[a.switch]()


if __name__ == "__main__":
    main()
