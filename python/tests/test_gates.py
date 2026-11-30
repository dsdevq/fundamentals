"""The gates fail the way a gate must: each tool, pointed at a bad file with this project's own
configuration, exits non-zero (blocked); pointed at a good file it exits zero (allowed).

The CI steps in .github/workflows/python.yml run the same tools over the real tree, so a gate
that stopped biting would show up here before it stops biting there.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def run(tmp: Path, *tool: str) -> subprocess.CompletedProcess[str]:
    shutil.copy(PYPROJECT, tmp / "pyproject.toml")
    return subprocess.run(
        [sys.executable, "-m", *tool], cwd=tmp, capture_output=True, text=True, check=False
    )


def write(tmp: Path, name: str, body: str) -> None:
    (tmp / name).write_text(body)


def test_mypy_strict_blocks_an_untyped_function(tmp_path: Path) -> None:
    write(tmp_path, "m.py", "def f(x):\n    return x\n")
    result = run(tmp_path, "mypy", "m.py")
    assert result.returncode != 0
    assert "no-untyped-def" in result.stdout


def test_mypy_strict_allows_a_typed_function(tmp_path: Path) -> None:
    write(tmp_path, "m.py", "def f(x: int) -> int:\n    return x\n")
    assert run(tmp_path, "mypy", "m.py").returncode == 0


def test_ruff_blocks_an_unused_import(tmp_path: Path) -> None:
    write(tmp_path, "m.py", "import os\n")
    result = run(tmp_path, "ruff", "check", "m.py")
    assert result.returncode != 0
    assert "F401" in result.stdout


def test_ruff_allows_a_clean_file(tmp_path: Path) -> None:
    write(tmp_path, "m.py", "x = 1\n")
    assert run(tmp_path, "ruff", "check", "m.py").returncode == 0


def test_ruff_format_blocks_an_unformatted_file(tmp_path: Path) -> None:
    write(tmp_path, "m.py", "x   =  1\n")
    assert run(tmp_path, "ruff", "format", "--check", "m.py").returncode != 0


def test_a_warning_fails_the_test_run(tmp_path: Path) -> None:
    write(
        tmp_path,
        "test_w.py",
        "import warnings\n\n\ndef test_warns() -> None:\n"
        "    warnings.warn('careful', UserWarning)\n",
    )
    result = run(tmp_path, "pytest", "-p", "no:cacheprovider", "test_w.py")
    assert result.returncode != 0
    assert "careful" in result.stdout


def test_a_quiet_test_run_passes(tmp_path: Path) -> None:
    write(tmp_path, "test_q.py", "def test_quiet() -> None:\n    assert True\n")
    assert run(tmp_path, "pytest", "-p", "no:cacheprovider", "test_q.py").returncode == 0


@pytest.mark.parametrize("tool", ["mypy", "ruff"])
def test_gate_tools_are_installed(tool: str) -> None:
    # A missing tool must fail here, not turn the gate tests above into silent passes.
    assert (
        subprocess.run([sys.executable, "-m", tool, "--version"], capture_output=True).returncode
        == 0
    )
