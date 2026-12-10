"""Every failure switch in demos/ runs end to end and still shows the outcome its README quotes.

Each demo's ``main(argv)`` returns the numbers the switch prints. A row below holds the outcome the
part README quotes for that switch (syslab/cache/README.md, syslab/ratelimit/README.md) and a check
of the returned numbers against it, so a demo that drifts from its README fails CI. The behaviour
itself is pinned by the test the README names for the switch, in the part's own test file.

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
        "ratelimit_demo.py",
        ["--switch", "burst"],
        "bucket lets 20 through, window lets 5",
        lambda allowed: allowed == [20, 5],
    ),
    Switch(
        "ratelimit_demo.py",
        ["--switch", "clock-skew"],
        "both drain 5; +1h refills both (5); -2h leaves both rejecting (0)",
        lambda allowed: allowed == [(5, 5, 0), (5, 5, 0)],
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
]


@pytest.mark.parametrize("switch", SWITCHES, ids=[" ".join(s.argv) for s in SWITCHES])
def test_failure_switch_shows_the_outcome_its_readme_quotes(
    switch: Switch, capsys: pytest.CaptureFixture[str]
) -> None:
    demo = runpy.run_path(str(DEMOS / switch.script))
    outcome = demo["main"](switch.argv)
    assert capsys.readouterr().out.strip(), "a failure switch must print what it demonstrates"
    assert switch.holds(outcome), f"README quotes {switch.readme!r}, the demo returned {outcome!r}"


@pytest.mark.parametrize("script", ["cache_demo.py", "ratelimit_demo.py"])
def test_unknown_switch_is_refused(
    script: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", [script, "--switch", "no-such-switch"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(DEMOS / script), run_name="__main__")
    assert exc.value.code == 2
