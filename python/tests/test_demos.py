"""Every failure switch in demos/ runs end to end, so a switch cannot rot unnoticed.

Warnings are errors here (pyproject filterwarnings), so a demo that starts warning fails too.
"""

import runpy
import sys
from pathlib import Path

import pytest

DEMOS = Path(__file__).resolve().parent.parent / "demos"

SWITCHES = [
    ("cache_demo.py", ["--switch", "baseline"]),
    ("cache_demo.py", ["--switch", "wrong-victim"]),
    ("cache_demo.py", ["--switch", "no-touch"]),
    ("cache_demo.py", ["--switch", "clock-skew"]),
    ("cache_demo.py", ["--switch", "stampede"]),
    ("cache_demo.py", ["--switch", "stampede", "--no-single-flight"]),
    ("ratelimit_demo.py", ["--switch", "burst"]),
    ("ratelimit_demo.py", ["--switch", "clock-skew"]),
    ("ratelimit_demo.py", ["--switch", "outage", "--fail", "open"]),
    ("ratelimit_demo.py", ["--switch", "outage", "--fail", "closed"]),
    ("ratelimit_demo.py", ["--switch", "retry-storm"]),
]


@pytest.mark.parametrize(("script", "argv"), SWITCHES, ids=[" ".join(s) for _, s in SWITCHES])
def test_failure_switch_runs_and_reports(
    script: str,
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "argv", [script, *argv])
    runpy.run_path(str(DEMOS / script), run_name="__main__")
    assert capsys.readouterr().out.strip(), "a failure switch must print what it demonstrates"


@pytest.mark.parametrize("script", ["cache_demo.py", "ratelimit_demo.py"])
def test_unknown_switch_is_refused(
    script: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", [script, "--switch", "no-such-switch"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(DEMOS / script), run_name="__main__")
    assert exc.value.code == 2
