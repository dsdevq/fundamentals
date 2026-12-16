"""Intent: fundamentals#7 exercise 5 asks CI to show one blessed case failing under its matching
failure switch and passing without it. The switch is applied from here, in a child pytest, so the
blessed test stays free of switch logic.
"""

import subprocess
import sys
from pathlib import Path

PYTHON_DIR = Path(__file__).resolve().parents[1]
CASE_1 = "tests/domain/test_domain_cache.py::test_case_01_a_read_saves_a_key_from_eviction"
NO_TOUCH = """
from syslab.cache import LRUCache
from syslab.cache.faults import ForgetsToTouch
LRUCache._touch = ForgetsToTouch._touch
"""


def run_case_1(switch: str) -> subprocess.CompletedProcess[str]:
    args = [CASE_1, "-v", "-p", "no:cacheprovider"]
    code = f"{switch}\nimport sys, pytest\nsys.exit(pytest.main({args!r}))"
    return subprocess.run(
        [sys.executable, "-c", code], cwd=PYTHON_DIR, capture_output=True, text=True, timeout=60
    )


def test_case_1_passes_without_a_switch() -> None:
    result = run_case_1(switch="")

    assert result.returncode == 0, result.stdout
    assert "1 passed" in result.stdout


def test_case_1_fails_under_the_no_touch_switch() -> None:
    result = run_case_1(switch=NO_TOUCH)

    assert result.returncode == 1, result.stdout
    assert "1 failed" in result.stdout
    assert 'assert "b" not in cache' in result.stdout
