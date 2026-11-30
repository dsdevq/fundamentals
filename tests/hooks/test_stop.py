"""Both-direction tests for the Stop hook: the turn cannot end on a red diff-scoped run.

Each test builds a throwaway git repo whose origin/main is its first commit, changes some files, and
replaces the three check commands with stubs, so no real ruff, mypy or pytest runs.

Run: tests/hooks/run.sh
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
STOP = os.path.join(REPO, ".claude", "hooks", "stop_check.py")


class StopCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "repo")
        os.makedirs(self.root)
        self.logfile = os.path.join(self.tmp.name, "hooks.log.jsonl")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.write("README.md", "base\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, *args], check=True, capture_output=True)

    def write(self, rel, text="x = 1\n"):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def stub(self, name, body):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)
        return path

    def stop_env(self, **extra):
        return dict(os.environ, FUND_STOP_ROOT=self.root, FUND_HOOK_LOG=self.logfile, **extra)

    def run_stop(self, event=None, **cmds):
        """cmds: python=, exercises=, hooks= stub scripts; an unset half fails loudly if it runs."""
        env = self.stop_env()
        for half in ("python", "exercises", "hooks"):
            env[f"FUND_STOP_{half.upper()}_CMD"] = cmds.get(half) or self.stub(f"never_{half}", f"echo {half} ran >&2; exit 1")
        return subprocess.run(
            [sys.executable, STOP], input=json.dumps(event or {"session_id": "s1"}), capture_output=True, text=True, env=env
        )

    def last_log(self):
        with open(self.logfile) as fh:
            return json.loads(fh.read().strip().splitlines()[-1])


class StopHookTests(StopCase):
    def test_blocked_when_the_python_half_is_red(self):
        self.write("python/syslab/new.py")
        red = self.stub("red", 'echo "tests/test_new.py::test_x FAILED"; echo "AssertionError: 1 != 2"; exit 1')
        r = self.run_stop(python=red)
        self.assertEqual(r.returncode, 2)
        self.assertIn("python half is red", r.stderr)
        self.assertIn("AssertionError", r.stderr)
        entry = self.last_log()
        self.assertEqual((entry["hook"], entry["file"], entry["decision"], entry["session"]), ("Stop", "python", "block:red", "s1"))

    def test_allowed_when_the_python_half_is_green(self):
        self.write("python/syslab/new.py")
        r = self.run_stop(python=self.stub("green", "exit 0"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.last_log()["decision"], "allow:green")

    def test_untracked_and_modified_files_both_count_as_the_diff(self):
        self.write("README.md", "changed\n")  # docs only: nothing runs
        self.assertEqual(self.run_stop().returncode, 0)
        self.write("python/tests/test_new.py")  # untracked python file: the python half runs
        self.assertEqual(self.run_stop().returncode, 2)

    def test_only_the_half_the_diff_touches_runs(self):
        self.write("exercises/rate_limiter.py")
        green = self.stub("green", "exit 0")
        self.assertEqual(self.run_stop(exercises=green).returncode, 0)  # python/hooks stubs would exit 1
        self.assertEqual(self.last_log()["file"], "exercises")

    def test_a_red_exercises_half_blocks_too(self):
        self.write("exercises/rate_limiter.py")
        r = self.run_stop(exercises=self.stub("red", "echo FAILED; exit 1"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("exercises half is red", r.stderr)

    def test_hook_edits_run_the_hooks_half(self):
        self.write(".claude/hooks/pre_tool_use.py")
        r = self.run_stop(hooks=self.stub("red", "echo FAILED; exit 1"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("hooks half is red", r.stderr)

    def test_docs_only_and_empty_diffs_run_nothing(self):
        self.assertEqual(self.run_stop().returncode, 0)  # empty diff
        self.assertEqual(self.last_log()["decision"], "skip:no-code-change")
        self.write("python/README.md", "docs\n")
        self.write("docs/notes.md", "docs\n")
        self.assertEqual(self.run_stop().returncode, 0)

    def test_stop_hook_active_never_loops(self):
        self.write("python/syslab/new.py")
        r = self.run_stop({"session_id": "s1", "stop_hook_active": True})
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.last_log()["decision"], "skip:stop-hook-active")

    def test_missing_tools_skip_the_half_instead_of_blocking(self):
        self.write("python/syslab/new.py")
        r = self.run_stop(python=self.stub("notools", "exit 77"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("skipped", r.stderr)
        self.assertEqual(self.last_log()["decision"], "warn:tools-missing")

    def test_a_tool_internal_error_exit_code_is_red_not_skipped(self):
        self.write("python/syslab/new.py")
        r = self.run_stop(python=self.stub("pytest-internal-error", "exit 3"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("python half is red (exit 3)", r.stderr)

    def test_a_hung_half_is_killed_and_counts_as_red(self):
        self.write("python/syslab/new.py")
        env = self.stop_env(FUND_STOP_HALF_TIMEOUT="1", FUND_STOP_PYTHON_CMD=self.stub("hang", "sleep 30"))
        r = subprocess.run([sys.executable, STOP], input="{}", capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("timed out", r.stderr)

    def test_no_origin_main_runs_every_half(self):
        self.write("README.md", "x\n")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        r = self.run_stop(python=self.stub("green", "exit 0"))
        self.assertEqual(r.returncode, 2)  # the exercises and hooks stubs fail loudly: all three ran
        self.assertIn("exercises half is red", r.stderr)


class RegisteredStopHookTests(StopCase):
    def test_stop_is_registered_once_and_refuses_a_red_run_through_the_shell(self):
        with open(os.path.join(REPO, ".claude", "settings.json")) as fh:
            groups = json.load(fh)["hooks"]["Stop"]
        commands = [h["command"] for g in groups for h in g["hooks"] if h["type"] == "command"]
        self.assertEqual(len(commands), 1)
        self.assertTrue(re.search(r"stop_check\.py", commands[0]))
        self.write("python/syslab/new.py")
        env = self.stop_env(CLAUDE_PROJECT_DIR=REPO, FUND_STOP_PYTHON_CMD=self.stub("red", "echo FAILED; exit 1"))
        r = subprocess.run(commands[0], shell=True, input="{}", capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stderr)


if __name__ == "__main__":
    unittest.main()
