#!/usr/bin/env python3
"""PreToolUse on Edit/Write/MultiEdit/NotebookEdit: block protected paths and network code in tests.

Exit 2 with a one-line reason on stderr blocks the call; the reason names the rule and the way out.
"""

import datetime
import json
import os
import re
import sys

# Solved reference solutions. A path is added here when its exercise is solved; the new retry/ and job-queue parts stay editable until then.
REFERENCE = (
    "python/syslab/cache/",
    "python/syslab/ratelimit/",
    "python/syslab/clock.py",
)
# Tests of the cases the owner blessed in fundamentals#7. Their expected values are the owner's, so a red one is
# a finding about the code and is never made green by editing the test.
BLESSED = "python/tests/domain/"
_CLIENTS = r"socket|ssl|urllib3|requests|httpx|aiohttp|ftplib|smtplib|urllib\.request|http\.client"
NETWORK_IMPORT = re.compile(
    rf"^[ \t]*import[ \t]+[^#\n]*(?<![\w.])(?:{_CLIENTS})\b"
    rf"|^[ \t]*from[ \t]+(?:{_CLIENTS})\b"
    r"|^[ \t]*from[ \t]+urllib[ \t]+import[ \t]+[^#\n]*\brequest\b"
    r"|^[ \t]*from[ \t]+http[ \t]+import[ \t]+[^#\n]*\bclient\b"
    r"|\burlopen\(",
    re.M,
)


def is_test_file(path):
    return path.startswith("python/tests/") and path.endswith(".py")


RULES = [
    (
        "reference-solution",
        lambda p, text: p.startswith(REFERENCE),
        "this is a solved reference solution and is not edited by the agent. Ask the owner, or add a new module next to it",
    ),
    (
        "owner-blessed-tests",
        lambda p, text: p.startswith(BLESSED),
        "these tests are blessed by the owner and are not edited by the agent. If one fails, file a bug; a case changes only when the owner changes it",
    ),
    (
        "no-network-in-tests",
        lambda p, text: is_test_file(p) and NETWORK_IMPORT.search(text) is not None,
        "tests run offline and deterministic: inject a fake instead of importing a network client",
    ),
]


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


def added_text(event):
    """The text a tool call would put into the file: Write content, Edit new_string, MultiEdit edits."""
    tool_input = event.get("tool_input") or {}
    parts = [tool_input.get("content"), tool_input.get("new_string"), tool_input.get("new_source")]
    parts += [e.get("new_string") for e in tool_input.get("edits") or [] if isinstance(e, dict)]
    return "\n".join(p for p in parts if isinstance(p, str))


def main():
    event = read_event()
    if event.get("tool_name") not in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return 0
    path = target_path(event, repo_root(event.get("cwd") or os.getcwd()))
    if path is None:
        return 0
    text = added_text(event)
    for name, matches, why in RULES:
        if matches(path, text):
            log("PreToolUse", path, "block:" + name, event)
            print(f"BLOCKED by rule '{name}' ({path}): {why}.", file=sys.stderr)
            return 2
    log("PreToolUse", path, "allow", event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
