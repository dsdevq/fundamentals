"""Every failure switch in demos/ runs end to end and still shows the outcome its README quotes.

Each demo's ``main(argv)`` returns the numbers the switch prints. A row below holds the outcome the
part README quotes for that switch (syslab/cache/README.md, syslab/ratelimit/README.md,
syslab/retry/README.md, syslab/jobqueue/README.md, syslab/sharding/README.md,
syslab/async_pitfalls/README.md, syslab/gateway/README.md) and a check of the returned numbers
against it, so a demo that drifts from its README fails CI. The behaviour itself is pinned by the
test the README names for the switch, in the part's own test file.

Warnings are errors here (pyproject filterwarnings), so a demo that starts warning fails too.
"""

import runpy
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import pytest

DEMOS = Path(__file__).resolve().parent.parent / "demos"


class Switch(NamedTuple):
    script: str
    argv: list[str]
    readme: str  # the outcome as the part README quotes it
    holds: Callable[[Any], bool]  # checks main(argv)'s return value against that outcome


SWITCHES = [
    Switch("cache_demo.py", ["--switch", "baseline"], "100% hit rate", lambda rate: rate == 1.0),
    Switch("cache_demo.py", ["--switch", "wrong-victim"], "~4% hit rate", lambda rate: rate < 0.1),
    Switch("cache_demo.py", ["--switch", "no-touch"], "~4% hit rate", lambda rate: rate < 0.1),
    Switch(
        "cache_demo.py",
        ["--switch", "clock-skew"],
        "+1h: live session gone; -2h: 60s entry served after 500s",
        lambda got: got == (None, "alice"),
    ),
    Switch("cache_demo.py", ["--switch", "stampede"], "backend called once", lambda n: n == 1),
    Switch(
        "cache_demo.py",
        ["--switch", "stampede", "--no-single-flight"],
        "backend called more than once",
        lambda n: n > 1,
    ),
    Switch(
        "cache_demo.py",
        ["--switch", "scan"],
        "working set 3 of 3 hits before the scan, 0 of 3 after",
        lambda got: got == (3, 0),
    ),
    Switch(
        "cache_demo.py",
        ["--switch", "dead-entries"],
        "lazy expiry evicts the live entry; purge_expired() first keeps it",
        lambda got: got == (None, "alice"),
    ),
    Switch(
        "cache_demo.py",
        ["--switch", "synchronized-expiry"],
        "no jitter: all 100 miss in one second; 50% jitter: at most 10 in any second",
        lambda peaks: peaks[0] == 100 and peaks[1] <= 10,
    ),
    Switch(
        "cache_demo.py",
        ["--switch", "stale-fill"],
        "plain fill: the read after the write gets the old 100; versioned fill: 120",
        lambda got: got == (100, 120),
    ),
    Switch(
        "ratelimit_demo.py",
        ["--switch", "burst"],
        "bucket lets 20 through, window lets 5",
        lambda allowed: allowed == [20, 5],
    ),
    Switch(
        "ratelimit_demo.py",
        ["--switch", "clock-skew"],
        "5 of 5 at every point without the -2h step; with it, the bucket 0 then 5, the window 0 "
        "then 0",
        lambda allowed: allowed == [((5, 5, 5, 5), (5, 5, 0, 5)), ((5, 5, 5, 5), (5, 5, 0, 0))],
    ),
    Switch(
        "ratelimit_demo.py",
        ["--switch", "outage", "--fail", "open"],
        "every request allowed during the outage",
        lambda got: all(got[1]),
    ),
    Switch(
        "ratelimit_demo.py",
        ["--switch", "outage", "--fail", "closed"],
        "every request rejected during the outage",
        lambda got: not any(got[1]),
    ),
    Switch(
        "ratelimit_demo.py",
        ["--switch", "retry-storm"],
        "1 of 1000 allowed, 999 retry again",
        lambda allowed: allowed == 1,
    ),
    Switch(
        "ratelimit_demo.py",
        ["--switch", "edge-burst"],
        "fixed window lets 10 through in 0.1s across a boundary, window log 5",
        lambda allowed: allowed == [10, 5],
    ),
    Switch(
        "ratelimit_demo.py",
        ["--switch", "distributed"],
        "3 servers with their own limit of 5 let 15 through, one shared limiter 5",
        lambda allowed: allowed == [15, 5],
    ),
    Switch(
        "retry_demo.py",
        ["--switch", "retry-storm"],
        "no jitter: all 1000 in one 100ms after the outage; full jitter: at most 163",
        lambda peaks: peaks == (1000, 163),
    ),
    Switch(
        "retry_demo.py",
        ["--switch", "amplification"],
        "every layer retrying: 27 calls at the bottom; only the top layer: 3",
        lambda calls: calls == (27, 3),
    ),
    Switch(
        "retry_demo.py",
        ["--switch", "non-idempotent"],
        "no idempotency key: charged twice; one key per payment: once",
        lambda charges: charges == (2, 1),
    ),
    Switch(
        "retry_demo.py",
        ["--switch", "no-deadline"],
        "no deadline: 4 calls after the caller left; a 1s deadline: 0",
        lambda late: late == (4, 0),
    ),
    Switch(
        "retry_demo.py",
        ["--switch", "ignore-retry-after"],
        "ignoring retry_after: 8 rejected calls; honouring it: 1",
        lambda rejected: rejected == (8, 1),
    ),
    Switch(
        "sharding_demo.py",
        ["--switch", "modulo"],
        "modulo: 8035 of 10000 keys move when a 5th node joins; the ring: 2165",
        lambda moved: moved == (8035, 2165),
    ),
    Switch(
        "sharding_demo.py",
        ["--switch", "no-vnodes"],
        "1 point per node: busiest node 2.06x the mean; 200 points: 1.09x",
        lambda ratio: round(ratio[0], 2) == 2.06 and round(ratio[1], 2) == 1.09,
    ),
    Switch(
        "sharding_demo.py",
        ["--switch", "remove-node"],
        "1 point per node: all its keys go to 1 neighbour; 200 points: 4",
        lambda heirs: heirs == (1, 4),
    ),
    Switch(
        "sharding_demo.py",
        ["--switch", "hot-key"],
        "one hot key: busiest node takes 60% of requests; in 8 copies: 29%",
        lambda share: round(share[0], 2) == 0.6 and round(share[1], 2) == 0.29,
    ),
    Switch(
        "sharding_demo.py",
        ["--switch", "vnode-replicas"],
        "replicas by vnode: 4632 of 10000 keys on fewer than 3 machines; by node: 0",
        lambda short: short == (4632, 0),
    ),
    Switch(
        "jobqueue_demo.py",
        ["--switch", "crash-before-ack"],
        "no idempotency key: charged twice; one key per payment: once",
        lambda charges: charges == (2, 1),
    ),
    Switch(
        "jobqueue_demo.py",
        ["--switch", "short-lease"],
        "1s lease on a 3s job: 2 workers run it at once; 10s lease: 1",
        lambda holders: holders == (2, 1),
    ),
    Switch(
        "jobqueue_demo.py",
        ["--switch", "short-retention"],
        "retention 10s: email sent twice; retention past the 63s redelivery window: once",
        lambda sent: sent == (2, 1),
    ),
    Switch(
        "jobqueue_demo.py",
        ["--switch", "poison"],
        "no max-delivery count: 65 deliveries in 1h and still queued; max 5: 5, then dead-lettered",
        lambda deliveries: deliveries == (65, 5),
    ),
    Switch(
        "jobqueue_demo.py",
        ["--switch", "out-of-order"],
        "plain queue: applied 2, 3, 1; ordered by account: 1, 2, 3",
        lambda orders: orders == ((2, 3, 1), (1, 2, 3)),
    ),
    Switch(
        "async_demo.py",
        ["--switch", "blocked-loop"],
        "blocking read on the loop: 0 heartbeats during it; in to_thread: at least 3",
        lambda beats: beats[0] == 0 and beats[1] >= 3,
    ),
    Switch(
        "async_demo.py",
        ["--switch", "lost-await"],
        "save(...) without await: nothing stored; await save(...): 1 item",
        lambda stored: stored == (0, 1),
    ),
    Switch(
        "async_demo.py",
        ["--switch", "no-backpressure"],
        "gather 1000 with no semaphore: 950 refused; Semaphore(50): 0",
        lambda refused: refused == (950, 0),
    ),
    Switch(
        "async_demo.py",
        ["--switch", "timeout-leak"],
        "asyncio.wait(timeout=): the job keeps stepping; asyncio.wait_for: 0 more steps",
        lambda steps: steps[0] >= 4 and steps[1] == 0,
    ),
    Switch(
        "async_demo.py",
        ["--switch", "swallowed-cancel"],
        "swallowed CancelledError: 3 of 3 tasks alive after shutdown; re-raised: 0",
        lambda alive: alive == (3, 0),
    ),
    Switch(
        "gateway_demo.py",
        ["--switch", "fallback-storm"],
        "no budget: the second backend's own 50 callers get 0 answers; budget 50: all 50",
        lambda own: own == (0, 50),
    ),
    Switch(
        "gateway_demo.py",
        ["--switch", "retry-amplification"],
        "gateway x3 and client x3: 9 calls reach the backend; client only: 3",
        lambda calls: calls == (9, 3),
    ),
    Switch(
        "gateway_demo.py",
        ["--switch", "quota-per-request"],
        "per request: 5200 tokens through a 1000-token quota; in tokens: 200",
        lambda tokens: tokens == (5200, 200),
    ),
    Switch(
        "gateway_demo.py",
        ["--switch", "unbounded-queue"],
        "unbounded: p99 19.8s; bounded at 16 with shedding: 2.0s",
        lambda p99: round(p99[0], 1) == 19.8 and round(p99[1], 1) == 2.0,
    ),
    Switch(
        "gateway_demo.py",
        ["--switch", "oversized-batch"],
        "batches of up to 64: p99 6.5s; up to 8: 1.4s",
        lambda p99: round(p99[0], 1) == 6.5 and round(p99[1], 1) == 1.4,
    ),
    Switch(
        "gateway_demo.py",
        ["--switch", "raw-cache-key"],
        "raw prompt key: 3 backend calls for 3 spellings; normalised key: 1",
        lambda calls: calls == (3, 1),
    ),
    Switch(
        "gateway_demo.py",
        ["--switch", "dropped-hop"],
        "trace drops the fallback: 1 backend hop shown; keeps it: 2",
        lambda hops: hops == (1, 2),
    ),
]


@pytest.mark.parametrize("switch", SWITCHES, ids=[" ".join(s.argv) for s in SWITCHES])
def test_failure_switch_shows_the_outcome_its_readme_quotes(
    switch: Switch, capsys: pytest.CaptureFixture[str]
) -> None:
    demo = runpy.run_path(str(DEMOS / switch.script))
    outcome = demo["main"](switch.argv)
    assert capsys.readouterr().out.strip(), "a failure switch must print what it demonstrates"
    assert switch.holds(outcome), f"README quotes {switch.readme!r}, the demo returned {outcome!r}"


@pytest.mark.parametrize(
    "script",
    [
        "cache_demo.py",
        "ratelimit_demo.py",
        "retry_demo.py",
        "jobqueue_demo.py",
        "sharding_demo.py",
        "async_demo.py",
        "gateway_demo.py",
    ],
)
def test_unknown_switch_is_refused(
    script: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", [script, "--switch", "no-such-switch"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(DEMOS / script), run_name="__main__")
    assert exc.value.code == 2
