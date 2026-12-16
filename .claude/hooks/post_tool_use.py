#!/usr/bin/env python3
"""PostToolUse on Edit/Write/MultiEdit: ruff-format the touched Python file.

Only the touched file under python/ is passed to ruff, with python/pyproject.toml as its config.
A missing or failing tool fails open with a logged warning.
"""

import datetime
import json
import os
import shlex
import shutil
import subprocess
import sys


# Infinitary runs a kept copy of this file alone, from a folder outside the repository: it imports
# nothing from beside it, and the repository comes from the call, never from __file__.
def read_event():
    try:
        return json.load(sys.stdin)
    except (ValueError, OSError):
        return {}


def repo_root(cwd):
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project and os.path.isdir(project):
        return os.path.realpath(project)
    here = os.path.realpath(cwd)
    probe = here
    while not os.path.exists(os.path.join(probe, ".git")):
        parent = os.path.dirname(probe)
        if parent == probe:
            return here
        probe = parent
    return probe


def target_path(event, root):
    """Repo-relative POSIX path of the file the tool call touched, or None."""
    tool_input = event.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(path, str) or not path:
        return None
    full = os.path.realpath(os.path.join(event.get("cwd") or root, path))
    try:
        rel = os.path.relpath(full, root)
    except ValueError:
        return None
    return rel.replace(os.sep, "/")


def log(hook, file, decision, event):
    """Append one JSON line {ts, session, hook, file, decision}; never raises."""
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    path = os.environ.get("FUND_HOOK_LOG") or os.path.join(state, "fundamentals-harness", "hooks.log.jsonl")
    line = {
        "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session": event.get("session_id", ""),
        "hook": hook,
        "file": file,
        "decision": decision,
    }
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
    except OSError:
        pass


def main():
    event = read_event()
    if event.get("tool_name") not in ("Edit", "Write", "MultiEdit"):
        return 0
    root = repo_root(event.get("cwd") or os.getcwd())
    path = target_path(event, root)
    if path is None or not path.startswith("python/") or not path.endswith(".py"):
        if path is not None:
            log("PostToolUse", path, "skip", event)
        return 0
    override = os.environ.get("FUND_HOOK_RUFF")
    argv = shlex.split(override) if override else ["ruff"]
    if shutil.which(argv[0]) is None:
        log("PostToolUse", path, "warn:tool-missing:ruff", event)
        print(f"harness warning: ruff not found; skipped formatting of {path}", file=sys.stderr)
        return 0
    cwd = os.path.join(root, "python")
    rel = os.path.relpath(os.path.join(root, path), cwd)
    try:
        proc = subprocess.run(argv + ["format", rel], cwd=cwd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log("PostToolUse", path, "warn:tool-failed", event)
        print(f"harness warning: ruff did not run on {path}: {exc}", file=sys.stderr)
        return 0
    if proc.returncode != 0:
        output = (proc.stdout + proc.stderr).strip()
        log("PostToolUse", path, "warn:tool-failed", event)
        print(f"harness warning: ruff exited {proc.returncode} on {path}: {output[-300:]}", file=sys.stderr)
        return 0
    log("PostToolUse", path, "formatted-clean", event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
