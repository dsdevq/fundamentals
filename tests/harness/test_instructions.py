"""Both-direction tests for the instruction-file gate: one blocked and one allowed case.

Run: tests/harness/run.sh
"""
import os
import sys
import tempfile
import unittest

REPO = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "scripts", "harness"))

import check_instructions  # noqa: E402


class InstructionGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def lines(self, n):
        return "".join(f"line {i}\n" for i in range(n))

    # blocked
    def test_blocked_over_the_line_limit(self):
        self.write("AGENTS.md", self.lines(100))
        self.write("CLAUDE.md", "@AGENTS.md\n")
        problems = check_instructions.check(self.root)
        self.assertTrue(any("limit" in p for p in problems), problems)

    def test_blocked_always_loaded_rule_counts_toward_the_limit(self):
        self.write("AGENTS.md", self.lines(60))
        self.write("CLAUDE.md", "@AGENTS.md\n")
        self.write(".claude/rules/everywhere.md", self.lines(40))
        self.assertTrue(any("limit" in p for p in check_instructions.check(self.root)))

    def test_blocked_dead_link(self):
        self.write("AGENTS.md", "see [rules](.claude/rules/none.md)\n")
        self.write("CLAUDE.md", "@AGENTS.md\n")
        self.assertEqual(check_instructions.check(self.root), ["AGENTS.md: dead link .claude/rules/none.md"])

    def test_blocked_claude_md_that_duplicates_instructions(self):
        self.write("AGENTS.md", "ok\n")
        self.write("CLAUDE.md", "ok\nmore\n")
        self.assertTrue(any("CLAUDE.md" in p for p in check_instructions.check(self.root)))

    def test_blocked_missing_agents_md(self):
        self.assertEqual(check_instructions.check(self.root), ["AGENTS.md is missing"])

    # allowed
    def test_allowed_pointer_under_the_limit(self):
        self.write("AGENTS.md", "[readme](README.md) [web](https://x.test) [anchor](#a)\n" + self.lines(50))
        self.write("README.md", "x\n")
        self.write("CLAUDE.md", "@AGENTS.md\n")
        self.assertEqual(check_instructions.check(self.root), [])

    def test_allowed_path_filtered_rule_is_not_always_loaded(self):
        self.write("AGENTS.md", self.lines(60))
        self.write("CLAUDE.md", "@AGENTS.md\n")
        self.write(".claude/rules/cache.md", '---\npaths:\n  - "python/**"\n---\n' + self.lines(80))
        self.write("python/a.py", "x = 1\n")
        self.assertEqual(check_instructions.check(self.root), [])

    # rules by concern
    def test_blocked_rule_without_a_paths_filter(self):
        self.write("AGENTS.md", "ok\n")
        self.write(".claude/rules/everywhere.md", "no front matter\n")
        problems = check_instructions.check(self.root)
        self.assertEqual(problems, [".claude/rules/everywhere.md: add a `paths:` filter so the rule loads only where it applies"])

    def test_blocked_rule_whose_paths_filter_matches_nothing(self):
        self.write("AGENTS.md", "ok\n")
        self.write(".claude/rules/old.md", '---\npaths:\n  - "python/gone/**"\n---\nbody\n')
        self.assertEqual(check_instructions.check(self.root), [".claude/rules/old.md: paths filter python/gone/** matches no file"])

    def test_allowed_rule_scoped_to_files_that_exist(self):
        self.write("AGENTS.md", "ok\n")
        self.write("python/syslab/cache/lru.py", "x = 1\n")
        self.write(".claude/rules/cache.md", '---\npaths:\n  - "python/syslab/cache/**"\n  - "python/tests/*.py"\n---\nbody\n')
        self.write("python/tests/t.py", "x = 1\n")
        self.assertEqual(check_instructions.check(self.root), [])

    # the real repo
    def test_this_repo_passes(self):
        self.assertEqual(check_instructions.check(REPO), [])


if __name__ == "__main__":
    unittest.main()
