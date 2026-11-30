#!/usr/bin/env python3
"""Stop: refuse the end of the turn while the diff-scoped checks are red.

The diff is the working tree against the merge-base with origin/main (untracked files included):
  python/**                          -> python half: ruff check, ruff format --check, mypy, pytest
  exercises/**                       -> exercises half: pytest (skeletons are skipped, not red)
  .claude/hooks/**, tests/hooks/**   -> hooks half: tests/hooks/run.sh
  docs only / empty diff / the rest  -> nothing runs
A half whose tools are not installed is skipped with a logged warning, never counted as red.
Red -> exit 2 with the first error lines on stderr. Green -> exit 0. `stop_hook_active` -> exit 0,
so the hook cannot loop. Read-only: it edits no file.
Test overrides: FUND_STOP_ROOT, FUND_STOP_PYTHON_CMD, FUND_STOP_EXERCISES_CMD, FUND_STOP_HOOKS_CMD,
FUND_STOP_HALF_TIMEOUT, FUND_HOOK_LOG.
"""

import os
import re
import signal
import subprocess
import sys
import time

import hooklib

ROOT = os.environ.get("FUND_STOP_ROOT") or hooklib.ROOT
SUMMARY_LINES = 20
HALF_TIMEOUT = int(os.environ.get("FUND_STOP_HALF_TIMEOUT") or 250)  # 3 halves x 250s = 750s, under the 900s hook timeout in settings.json
ERROR_RE = re.compile(r"error|fail|\bE\d{3}\b|\bF\d{3}\b|Traceback|assert", re.I)
SKIPPED = 77  # exit code a half uses for "my tools are not installed here"; no tool a half runs exits 77

PY = 'PY=python3; [ -x .venv/bin/python ] && PY="$PWD/.venv/bin/python"'
PYTHON_CMD = (
    "set -e; cd python; " + PY + "; "
    '"$PY" -c "import ruff, mypy, pytest" 2>/dev/null || exit ' + str(SKIPPED) + "; "
    '"$PY" -m ruff check .; "$PY" -m ruff format --check .; "$PY" -m mypy; "$PY" -m pytest -q'
)
EXERCISES_CMD = (
    "set -e; cd exercises; " + PY + "; "
    '"$PY" -c "import pytest" 2>/dev/null || exit ' + str(SKIPPED) + "; "
    '"$PY" -m pytest -q'
)
HOOKS_CMD = "set -e; command -v jq >/dev/null 2>&1 || exit " + str(SKIPPED) + "; tests/hooks/run.sh"

HALVES = (
    ("python", "FUND_STOP_PYTHON_CMD", PYTHON_CMD),
    ("exercises", "FUND_STOP_EXERCISES_CMD", EXERCISES_CMD),
    ("hooks", "FUND_STOP_HOOKS_CMD", HOOKS_CMD),
)


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True)


def changed_files():
    """Changed paths vs the merge-base with origin/main, or None when it cannot be computed."""
    base = git("merge-base", "HEAD", "origin/main")
    if base.returncode != 0:
        return None
    diff = git("diff", "--name-only", base.stdout.strip())
    other = git("ls-files", "--others", "--exclude-standard")
    if diff.returncode != 0 or other.returncode != 0:
        return None
    return sorted(set(diff.stdout.split("\n") + other.stdout.split("\n")) - {""})


def halves(files):
    """Which halves to run: a set of half names."""
    if files is None:
        return {name for name, _, _ in HALVES}
    out = set()
    for f in files:
        if f.startswith("python/") and not f.endswith(".md"):
            out.add("python")
        elif f.startswith("exercises/") and not f.endswith(".md"):
            out.add("exercises")
        elif f.startswith((".claude/hooks/", "tests/hooks/")) and not f.endswith(".md"):
            out.add("hooks")
    return out


def run_half(cmd):
    try:
        proc = subprocess.Popen(
            ["bash", "-c", cmd], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True
        )
    except OSError as exc:
        return 1, f"half did not start: {exc}"
    try:
        output, _ = proc.communicate(timeout=HALF_TIMEOUT)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        return 1, f"half timed out after {HALF_TIMEOUT}s"
    return proc.returncode, output


def summarize(output):
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    hits = [line for line in lines if ERROR_RE.search(line)] or lines[-SUMMARY_LINES:]
    return "\n".join(hits[:SUMMARY_LINES])


def main():
    event = hooklib.read_event()
    if event.get("stop_hook_active"):
        hooklib.log("Stop", "-", "skip:stop-hook-active", event)
        return 0
    start = time.monotonic()
    todo = halves(changed_files())
    if not todo:
        hooklib.log("Stop", "-", "skip:no-code-change", event, seconds=0)
        return 0
    ran, skipped = [], []
    for name, env, default in HALVES:
        if name not in todo:
            continue
        code, output = run_half(os.environ.get(env) or default)
        if code == SKIPPED:
            print(f"harness warning: {name} half skipped, its tools are not installed here", file=sys.stderr)
            skipped.append(name)
            continue
        ran.append(name)
        if code != 0:
            hooklib.log("Stop", name, "block:red", event, seconds=round(time.monotonic() - start, 1))
            print(f"Stop refused: {name} half is red (exit {code}). Fix it before ending the turn:\n{summarize(output)}", file=sys.stderr)
            return 2
    decision = "allow:green" if ran else "warn:tools-missing"
    hooklib.log("Stop", "+".join(ran or skipped), decision, event, seconds=round(time.monotonic() - start, 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
