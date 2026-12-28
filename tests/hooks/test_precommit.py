"""Both-direction tests for the pre-commit gate (.githooks/pre-commit), which carries the Stop hook's
gates to sessions run by Infinitary, where the Stop hook never runs.

Each test builds a throwaway git repo, stages a change, and replaces the gate command with a stub
that passes or fails, so no real ruff, mypy or pytest runs.

Run: tests/hooks/run.sh
"""

import os
import subprocess
import tempfile
import unittest

REPO = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
HOOK = os.path.join(REPO, ".githooks", "pre-commit")


class PreCommitCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.root)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.write("README.md", "base\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, *args], check=True, capture_output=True)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def stage(self, rel, text):
        self.write(rel, text)
        self.git("add", rel)

    def run_hook(self, gate):
        env = dict(os.environ, FUND_PRECOMMIT_CMD=gate)
        return subprocess.run(["bash", HOOK], cwd=self.root, env=env, capture_output=True, text=True)


class PreCommitTests(PreCommitCase):
    def test_a_staged_code_change_is_refused_when_the_gate_is_red(self):
        self.stage("python/syslab/clock.py", "x = 1\n")
        result = self.run_hook("exit 1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("pre-commit refused", result.stderr)

    def test_a_staged_code_change_passes_when_the_gate_is_green(self):
        self.stage("python/syslab/clock.py", "x = 1\n")
        result = self.run_hook("exit 0")
        self.assertEqual(result.returncode, 0)

    def test_a_markdown_only_commit_runs_no_gate(self):
        self.stage("docs/notes.md", "# notes\n")
        result = self.run_hook("exit 1")
        self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
