# Sharding with consistent hashing

`HashRing(nodes, vnodes=100, replicas=1, hash_fn=md5_hash)` in [`ring.py`](ring.py), the hashes in
[`hashing.py`](hashing.py), the failure-injection variants in [`faults.py`](faults.py), and the
placement and load measures the demo and benchmark share in [`load.py`](load.py).

## How it works

- Keys and nodes are hashed onto one circle of integers. `owner(key)` takes the first point
  clockwise from the key's hash (wrapping past the last point to the first); that point belongs to a
  physical node.
- Each node puts `vnodes` points on the circle, hashed from `"{node}#{i}"`. One point per node is
  the textbook ring; many points per node are what make it even.
- Adding a node takes over only the arcs just before its own points, so only keys that now belong
  to the new node move; removing a node hands only its own keys on. About 1/N of the keys move,
  where `ModuloSharder` (`hash % len(nodes)`) moves about N/(N+1) of them.
- `owners(key)` is the replica set: the next `replicas` distinct physical nodes clockwise, primary
  first. It returns fewer if the ring has fewer nodes.
- The hash is a parameter. `md5_hash` (64 bits, well mixed) is the default and `crc32_hash` (32
  bits, cheap) the alternative; both are stable across runs, unlike Python's salted `hash`.
- `add` and `remove` rebuild the sorted point list, O(V log V) for V total points. A lookup is one
  binary search, O(log V). A real system updates the list in place and moves the data, which this
  lab does not model: it counts which keys would move.

## Failure modes

| Mode | What happens |
|---|---|
| Modulo hashing | `hash % N` changes the owner of nearly every key when N changes, so adding one node to 4 turns most of a cache cold and sends a wave of misses to the database. |
| No virtual nodes | N random points cut the circle into unequal arcs. The luckiest node owns several times the mean, and adding nodes does not smooth it out quickly. |
| Removal without virtual nodes | The removed node's one arc joins its clockwise neighbour, which now holds double load while the others gain nothing; if it falls over, the next one inherits both. |
| Hot key | Placement balances keys, not requests. One key with half the traffic keeps one node at half the load on any ring, however even the key counts are. |
| Replicas by virtual node | Taking the next R points as replicas ignores that neighbouring points often belong to one node, so a key's "3 replicas" can be one machine: one failure loses all of them. |
| Hash that mixes poorly | Keys that differ in a few characters can land close together. The ring is only as even as its hash. |

## Trade-offs

- **Virtual nodes**: more points per node give an even load and a smooth rebalance (a leaving node's
  keys spread over every survivor), at the price of memory, slower joins and a larger lookup list.
  The benchmark shows the load spread falling from about 2.2x the mean at 1 point to about 1.1x at
  200, with the moved fraction close to the ideal from about 50 on.
- **Ring vs modulo**: modulo is one line, even and needs no state; it is fine when a change of N
  means a full rebuild anyway. The ring pays a sorted list for moving 1/N instead of most.
- **Rendezvous hashing** (highest score per node wins) needs no ring and no virtual nodes and
  spreads a leaving node's keys evenly, at O(N) per lookup; not implemented here.
- **Replication factor**: more replicas survive more failures, cost R times the storage and write
  work, and when a node dies its load moves to the next replicas, so they need headroom.
- **Hot keys**: a ring cannot fix them. Split the key into copies (`hot#0` to `hot#7`) and read a
  random one, cache it in front, or give it a dedicated node; each costs consistency or complexity.
- **Sharding rate limits**: the rate limiter's `distributed` switch shows N per-server copies of one
  limit allow N times the limit. Put a ring in front instead: `ring.owner(tenant)` picks the one
  limiter that holds that tenant's counter, so the tenant meets its limit once, from any server.
  The price is a network hop to the owner, and a hot tenant overloads its owner (the hot-key row
  above). When the owner is removed its tenants arrive at a limiter with an empty window, so for one
  window they are allowed again. `tests/test_sharding.py::test_sharding_tenants_across_limiters_holds_one_limit_where_n_copies_allow_n_times_it`
  pins the 5 against 15.

## Failure switches

`python demos/sharding_demo.py --switch NAME`. Each switch prints the failing side, then the fixed
side. All use 10000 keys on nodes `n0` to `n4` and the default `md5_hash`.

Predict first: each row gives the command and the question. Run it, then open the answer, which
names the test that pins the behaviour. `tests/test_demos.py` fails if a demo drifts from the
outcome quoted here.

| Run | Predict | Answer |
|---|---|---|
| `--switch modulo` | 4 nodes hold 10000 keys and a 5th joins: how many keys change owner with `hash % N`, and how many on a ring? | <details><summary>outcome, test</summary>Modulo moves 8035 (about 4/5), the ring 2165 (the ideal 1/5 is 2000), and every moved key goes to the new node. Pinned by <code>tests/test_sharding.py::test_modulo_moves_most_keys_on_a_join_where_the_ring_moves_about_one_in_n</code>.</details> |
| `--switch no-vnodes` | 5 nodes, 10000 keys: how many times the mean does the busiest node hold with 1 point per node, and with 200? | <details><summary>outcome, test</summary>2.06x with 1 point (4125 keys against a mean of 2000), 1.09x with 200. Pinned by <code>tests/test_sharding.py::test_a_ring_without_virtual_nodes_skews_load_where_200_per_node_evens_it_out</code>.</details> |
| `--switch remove-node` | One of 5 nodes leaves: how many surviving nodes take over its keys with 1 point per node, and with 200? | <details><summary>outcome, test</summary>1 with one point: its 971 keys all land on `n4`. 4 with 200 points: every survivor takes a share (2030 keys split 541, 600, 547, 342). Pinned by <code>tests/test_sharding.py::test_without_virtual_nodes_a_removed_node_lands_whole_on_one_neighbour</code>.</details> |
| `--switch hot-key` | 5000 of 10000 requests ask for one key, the rest are spread over 5000 keys, on a ring of 200 points per node: what share does the busiest node take? And when the hot key is split into 8 copies? | <details><summary>outcome, test</summary>60% with the key as is (its 50% plus the node's ordinary share); 29% in 8 copies. Even placement does not even out requests. Pinned by <code>tests/test_sharding.py::test_a_hot_key_overloads_one_node_on_any_ring_until_it_is_split_into_copies</code>.</details> |
| `--switch vnode-replicas` | 5 nodes, 100 points each, 3 replicas per key: for how many keys do the replicas sit on fewer than 3 machines when replicas are the next 3 points, and when they are the next 3 distinct nodes? | <details><summary>outcome, test</summary>4632 of 10000 keys when picked by virtual node, 0 when picked by node. Pinned by <code>tests/test_sharding.py::test_replicas_by_virtual_node_often_share_a_machine_where_by_node_never_do</code>.</details> |

`python benchmarks/bench_sharding.py` prints, per virtual-node count, the keys moved when an 11th
node joins 10, the busiest node's load over the mean, and the wall-time cost of one lookup, then
the modulo row for comparison. Moved and spread are counts, the same on every machine; the lookup
column is not.

## Questions to be able to answer

Why does adding a server to `hash % N` flush a cache, and what moves on a ring? Why do virtual
nodes even the load, and what do they cost? What happens to a leaving node's load with and without
them? A key gets half the traffic: what does the ring do, and what do you do? Where should the
replicas of a key live, and what breaks if two share a rack? How would you shard the rate limiter's
counters by tenant, and what happens to a tenant's count when its limiter's node is replaced? What
would rendezvous hashing change?
