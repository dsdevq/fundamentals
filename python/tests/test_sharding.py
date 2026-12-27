"""Consistent hashing: what the ring promises and what each failure switch breaks.

The switch tests use the same inputs as demos/sharding_demo.py, so the README's quoted outcomes are
the ones asserted here.
"""

import pytest

from syslab.clock import ManualClock
from syslab.ratelimit import SlidingWindowLimiter
from syslab.sharding import HashRing, crc32_hash
from syslab.sharding.faults import ModuloSharder, VnodeReplicaRing
from syslab.sharding.load import keys, load, moved, placement, skew

KEYS = keys(10_000)
NODES = [f"n{i}" for i in range(5)]


def test_a_key_always_maps_to_the_same_node_and_the_same_ring_built_twice_agrees() -> None:
    a, b = HashRing(NODES), HashRing(reversed(NODES))
    assert [a.owner(k) for k in KEYS[:200]] == [b.owner(k) for k in KEYS[:200]]


def test_ring_wraps_past_the_last_point_to_the_first() -> None:
    ring = HashRing(["a", "b"], vnodes=1, hash_fn=lambda s: {"a#0": 10, "b#0": 20}.get(s, 25))
    assert ring.owner("past-the-end") == "a"  # 25 is after b's point at 20, so the circle wraps
    assert ring.owner("x") == "a"


def test_adding_a_node_moves_only_keys_that_go_to_the_new_node() -> None:
    ring = HashRing(NODES[:4])
    before = placement(ring, KEYS)
    ring.add("n4")
    after = placement(ring, KEYS)
    assert {after[k] for k in KEYS if after[k] != before[k]} == {"n4"}


def test_removing_a_node_moves_only_the_keys_it_owned() -> None:
    ring = HashRing(NODES)
    before = placement(ring, KEYS)
    ring.remove("n2")
    after = placement(ring, KEYS)
    assert all(before[k] == "n2" for k in KEYS if after[k] != before[k])
    assert all(after[k] != "n2" for k in KEYS)


def test_pluggable_hash_changes_the_placement() -> None:
    md5 = placement(HashRing(NODES), KEYS)
    crc = placement(HashRing(NODES, hash_fn=crc32_hash), KEYS)
    assert sum(md5[k] != crc[k] for k in KEYS) > 0


def test_an_empty_ring_has_no_owner_and_bad_settings_are_refused() -> None:
    with pytest.raises(LookupError):
        HashRing().owner("k")
    with pytest.raises(ValueError):
        HashRing(vnodes=0)
    with pytest.raises(ValueError):
        HashRing(replicas=0)
    with pytest.raises(ValueError):
        HashRing(["a", "a"])


def test_replicas_are_distinct_machines_primary_first_and_capped_by_the_node_count() -> None:
    ring = HashRing(NODES, replicas=3)
    assert all(len(set(ring.owners(k))) == 3 for k in KEYS)
    assert all(ring.owners(k)[0] == ring.owner(k) for k in KEYS)
    assert len(HashRing(["a", "b"], replicas=3).owners("k")) == 2


def test_modulo_moves_most_keys_on_a_join_where_the_ring_moves_about_one_in_n() -> None:
    modulo, ring = ModuloSharder(NODES[:4]), HashRing(NODES[:4])
    m_before, r_before = placement(modulo, KEYS), placement(ring, KEYS)
    modulo.add("n4")
    ring.add("n4")
    assert moved(m_before, placement(modulo, KEYS)) == 8035  # about 4/5 of the keys
    assert moved(r_before, placement(ring, KEYS)) == 2165  # about 1/5: the ideal is 2000


def test_a_ring_without_virtual_nodes_skews_load_where_200_per_node_evens_it_out() -> None:
    one = skew(load(HashRing(NODES, vnodes=1), KEYS, NODES))
    many = skew(load(HashRing(NODES, vnodes=200), KEYS, NODES))
    assert one > 2.0  # busiest node holds 4125 of 10000 keys, the mean is 2000
    assert many < 1.1 + 0.01


def test_without_virtual_nodes_a_removed_node_lands_whole_on_one_neighbour() -> None:
    def heirs(vnodes: int) -> set[str]:
        ring = HashRing(NODES, vnodes=vnodes)
        before = placement(ring, KEYS)
        ring.remove("n2")
        after = placement(ring, KEYS)
        return {after[k] for k in KEYS if before[k] == "n2"}

    assert heirs(1) == {"n4"}
    assert heirs(200) == {"n0", "n1", "n3", "n4"}


def test_a_hot_key_overloads_one_node_on_any_ring_until_it_is_split_into_copies() -> None:
    cold = keys(5_000, "cold:")
    ring = HashRing(NODES, vnodes=200)  # already even for ordinary keys

    def top_share(requests: list[str]) -> float:
        return max(load(ring, requests, NODES).values()) / len(requests)

    assert top_share(cold + ["hot"] * 5_000) >= 0.5  # the hot key alone is half the traffic
    assert top_share(cold + [f"hot#{i % 8}" for i in range(5_000)]) < 0.35


def test_replicas_by_virtual_node_often_share_a_machine_where_by_node_never_do() -> None:
    by_vnode = VnodeReplicaRing(NODES, replicas=3)
    by_node = HashRing(NODES, replicas=3)
    assert sum(len(set(by_vnode.owners(k))) < 3 for k in KEYS) == 4632
    assert sum(len(set(by_node.owners(k))) < 3 for k in KEYS) == 0


def test_sharding_tenants_across_limiters_holds_one_limit_where_n_copies_allow_n_times_it() -> None:
    clock = ManualClock()
    limiters = {n: SlidingWindowLimiter(5, 1.0, clock=clock) for n in NODES[:3]}
    ring = HashRing(limiters)
    copies = [SlidingWindowLimiter(5, 1.0, clock=clock) for _ in range(3)]
    sharded = sum(limiters[ring.owner("tenant-7")].allow() for _ in range(30))
    spread = sum(copies[i % 3].allow() for i in range(30))
    assert (sharded, spread) == (5, 15)
