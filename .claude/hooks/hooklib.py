"""Shared helpers for the Claude Code hooks. Plain Python, no model call, standard library only."""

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


def target_path(event):
    """Repo-relative POSIX path of the file the tool call touched, or None."""
    tool_input = event.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(path, str) or not path:
        return None
    root = os.path.realpath(event.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or ROOT)
    full = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    try:
        rel = os.path.relpath(full, ROOT)
    except ValueError:
        return None
    return rel.replace(os.sep, "/")


def added_text(event):
    """The text a tool call would put into the file: Write content, Edit new_string, MultiEdit edits."""
    tool_input = event.get("tool_input") or {}
    parts = [tool_input.get("content"), tool_input.get("new_string"), tool_input.get("new_source")]
    parts += [e.get("new_string") for e in tool_input.get("edits") or [] if isinstance(e, dict)]
    return "\n".join(p for p in parts if isinstance(p, str))


def log(hook, file, decision, event=None, **extra):
    """Append one JSON line {ts, session, hook, file, decision, ...extra}; never raises."""
    path = os.environ.get("FUND_HOOK_LOG") or os.path.join(ROOT, ".claude", "hooks.log.jsonl")
    line = {
        "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session": (event or {}).get("session_id", ""),
        "hook": hook,
        "file": file,
        "decision": decision,
    }
    line.update(extra)
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
    except OSError:
        pass
