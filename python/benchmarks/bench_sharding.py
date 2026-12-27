"""Consistent hashing by virtual-node count. Run: python benchmarks/bench_sharding.py

Keys moved and load spread are counts over a fixed key set, so they are the same on every machine;
only the last column, the cost of one lookup, is wall time.
"""

from __future__ import annotations

import time

from syslab.sharding import HashRing
from syslab.sharding.faults import ModuloSharder
from syslab.sharding.load import keys, load, moved, placement, skew

KEYS = keys(50_000)
NODES = [f"n{i}" for i in range(10)]
JOINER = "n10"
VNODES = [1, 10, 50, 100, 200, 500]


def vnode_rows() -> None:
    print(
        f"{len(KEYS)} keys, {len(NODES)} nodes, then an 11th joins (the ideal is 1/11 = "
        f"{len(KEYS) // 11} keys moved)"
    )
    print(f"{'vnodes/node':>11} {'keys moved':>10} {'busiest/mean':>12} {'lookup':>9}")
    for v in VNODES:
        ring = HashRing(NODES, vnodes=v)
        spread = skew(load(ring, KEYS, NODES))
        before = placement(ring, KEYS)
        ring.add(JOINER)
        n_moved = moved(before, placement(ring, KEYS))
        start = time.perf_counter()
        for k in KEYS:
            ring.owner(k)
        ns = (time.perf_counter() - start) / len(KEYS) * 1e9
        print(f"{v:>11} {n_moved:>10} {spread:>12.2f} {ns:>7.0f}ns")
    modulo = ModuloSharder(NODES)
    spread = skew(load(modulo, KEYS, NODES))
    before = placement(modulo, KEYS)
    modulo.add(JOINER)
    n_moved = moved(before, placement(modulo, KEYS))
    print(f"{'modulo':>11} {n_moved:>10} {spread:>12.2f}")
    print("busiest/mean is measured before the 11th node joins; vnodes cost memory and join time")


def main() -> None:
    vnode_rows()


if __name__ == "__main__":
    main()
