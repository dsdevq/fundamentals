#!/usr/bin/env python3
"""PreToolUse on Edit/Write/MultiEdit/NotebookEdit: block protected paths and network code in tests.

Exit 2 with a one-line reason on stderr blocks the call; the reason names the rule and the way out.
"""

import re
import sys

import hooklib

# Solved reference solutions and the owner's hand-written exercises. A path is added here when its
# exercise is solved; the new retry/ and job-queue parts stay editable until then.
REFERENCE = (
    "python/syslab/cache/",
    "python/syslab/ratelimit/",
    "python/syslab/clock.py",
)
NETWORK_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+(?:socket|ssl|http\.client|urllib\.request|urllib3|requests|httpx|aiohttp|ftplib|smtplib)\b"
    r"|\burlopen\(",
    re.M,
)


def is_test_file(path):
    return path.startswith("python/tests/") and path.endswith(".py")


RULES = [
    (
        "exercises-owner-only",
        lambda p, text: p.startswith("exercises/") and p != "exercises/README.md",
        "exercises/ is hand-written by the owner: AI reviews, never writes. Leave a review comment instead",
    ),
    (
        "reference-solution",
        lambda p, text: p.startswith(REFERENCE),
        "this is a solved reference solution and is not edited by the agent. Ask the owner, or add a new module next to it",
    ),
    (
        "no-network-in-tests",
        lambda p, text: is_test_file(p) and NETWORK_IMPORT.search(text) is not None,
        "tests run offline and deterministic: inject a fake instead of importing a network client",
    ),
]


def main():
    event = hooklib.read_event()
    if event.get("tool_name") not in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return 0
    path = hooklib.target_path(event)
    if path is None:
        return 0
    text = hooklib.added_text(event)
    for name, matches, why in RULES:
        if matches(path, text):
            hooklib.log("PreToolUse", path, "block:" + name, event)
            print(f"BLOCKED by rule '{name}' ({path}): {why}.", file=sys.stderr)
            return 2
    hooklib.log("PreToolUse", path, "allow", event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
