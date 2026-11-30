#!/usr/bin/env python3
"""PostToolUse on Edit/Write/MultiEdit: ruff-format the touched Python file, report what is left.

Only the touched file under python/ is passed to ruff, with python/pyproject.toml as its config.
Remaining `ruff check` violations go back to the model as additionalContext. A missing tool fails
open with a logged warning.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys

import hooklib


def main():
    event = hooklib.read_event()
    if event.get("tool_name") not in ("Edit", "Write", "MultiEdit"):
        return 0
    path = hooklib.target_path(event)
    if path is None or not path.startswith("python/") or not path.endswith(".py"):
        if path is not None:
            hooklib.log("PostToolUse", path, "skip", event)
        return 0
    override = os.environ.get("FUND_HOOK_RUFF")
    argv = shlex.split(override) if override else ["ruff"]
    if shutil.which(argv[0]) is None:
        hooklib.log("PostToolUse", path, "warn:tool-missing:ruff", event)
        print(f"harness warning: ruff not found; skipped formatting of {path}", file=sys.stderr)
        return 0
    cwd = os.path.join(hooklib.ROOT, "python")
    rel = os.path.relpath(os.path.join(hooklib.ROOT, path), cwd)
    steps = [(["format", rel], ()), (["check", rel], (1,))]
    for args, violation_codes in steps:
        try:
            proc = subprocess.run(argv + args, cwd=cwd, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            hooklib.log("PostToolUse", path, "warn:tool-failed", event)
            print(f"harness warning: ruff did not run on {path}: {exc}", file=sys.stderr)
            return 0
        output = (proc.stdout + proc.stderr).strip()
        if proc.returncode == 0:
            continue
        if proc.returncode in violation_codes:
            hooklib.log("PostToolUse", path, "violations", event)
            context = f"ruff formatted {path} but violations remain; fix them:\n{output[-4000:]}"
            json.dump({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context}}, sys.stdout)
            return 0
        hooklib.log("PostToolUse", path, "warn:tool-failed", event)
        print(f"harness warning: ruff exited {proc.returncode} on {path}: {output[-300:]}", file=sys.stderr)
        return 0
    hooklib.log("PostToolUse", path, "formatted-clean", event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
