"""Helpers for stop_check.py, which only Claude Code sessions opened by hand run.

pre_tool_use.py and post_tool_use.py do not import this: Infinitary runs each as a lone copy.
"""

import datetime
import json
import os
import sys

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def read_event():
    try:
        return json.load(sys.stdin)
    except (ValueError, OSError):
        return {}


def log(hook, file, decision, event=None, **extra):
    """Append one JSON line {ts, session, hook, file, decision, ...extra}; never raises."""
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    path = os.environ.get("FUND_HOOK_LOG") or os.path.join(state, "fundamentals-harness", "hooks.log.jsonl")
    line = {
        "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session": (event or {}).get("session_id", ""),
        "hook": hook,
        "file": file,
        "decision": decision,
    }
    line.update(extra)
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
    except OSError:
        pass
