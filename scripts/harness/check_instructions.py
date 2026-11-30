#!/usr/bin/env python3
"""Check the always-loaded agent instructions: under 100 lines in total, no dead relative links.

Always-loaded = CLAUDE.md, AGENTS.md and every .claude/rules/*.md without a `paths:` front matter
(a rule with `paths:` loads only when a matching file is touched). `@file` imports in CLAUDE.md are
followed once, so `@AGENTS.md` is counted a single time.

Run: python3 scripts/harness/check_instructions.py [repo_root]   (exit 1 on any problem)
"""
import os
import re
import sys

LIMIT = 100
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def has_paths_filter(text):
    if not text.startswith("---\n"):
        return False
    end = text.find("\n---", 4)
    return end != -1 and re.search(r"^paths:", text[4:end], re.M) is not None


def always_loaded(root):
    """Repo-relative paths of the instruction files loaded into every session."""
    found = [name for name in ("CLAUDE.md", "AGENTS.md") if os.path.isfile(os.path.join(root, name))]
    rules = os.path.join(root, ".claude", "rules")
    if os.path.isdir(rules):
        for name in sorted(os.listdir(rules)):
            rel = f".claude/rules/{name}"
            if name.endswith(".md") and not has_paths_filter(read(os.path.join(root, rel))):
                found.append(rel)
    return found


def dead_links(root, rel):
    base = os.path.dirname(os.path.join(root, rel))
    bad = []
    for target in LINK_RE.findall(read(os.path.join(root, rel))):
        if re.match(r"[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
            continue
        if not os.path.exists(os.path.join(base, target.split("#")[0])):
            bad.append(f"{rel}: dead link {target}")
    return bad


def check(root):
    """Return a list of problems; empty means the instructions pass."""
    problems = []
    files = always_loaded(root)
    if "AGENTS.md" not in files:
        return ["AGENTS.md is missing"]
    claude = os.path.join(root, "CLAUDE.md")
    if os.path.isfile(claude) and read(claude).split() != ["@AGENTS.md"]:
        problems.append("CLAUDE.md must contain only `@AGENTS.md` so the instructions have one home")
    total = sum(len(read(os.path.join(root, f)).splitlines()) for f in files if f != "CLAUDE.md")
    total += 1 if os.path.isfile(claude) else 0
    if total >= LIMIT:
        problems.append(f"always-loaded instructions are {total} lines ({', '.join(files)}); limit is under {LIMIT}")
    for rel in files:
        problems += dead_links(root, rel)
    return problems


def main():
    root = os.path.realpath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    problems = check(root)
    for p in problems:
        print(f"FAIL: {p}", file=sys.stderr)
    if not problems:
        print(f"instructions ok: {', '.join(always_loaded(root))}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
