"""Both-direction tests for the Claude Code hooks: one blocked and one allowed case per hook.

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
HOOKS = os.path.join(REPO, ".claude", "hooks")


class HookCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logfile = os.path.join(self.tmp.name, "hooks.log.jsonl")

    def stub(self, name, body):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)
        return path

    def run_script(self, argv, event, **env):
        e = dict(os.environ, FUND_HOOK_LOG=self.logfile, **env)
        return subprocess.run(argv, input=json.dumps(event), capture_output=True, text=True, env=e)

    def run_file_hook(self, script, tool, rel_path, tool_input=None, **env):
        tool_input = dict(tool_input or {}, file_path=os.path.join(REPO, rel_path))
        event = {"tool_name": tool, "cwd": REPO, "session_id": "s1", "tool_input": tool_input}
        return self.run_script([sys.executable, os.path.join(HOOKS, script)], event, **env)

    def last_log(self):
        with open(self.logfile) as fh:
            return json.loads(fh.read().strip().splitlines()[-1])


class PreToolUseTests(HookCase):
    def test_blocked_edit_of_a_reference_solution(self):
        p = "python/syslab/cache/lru.py"
        r = self.run_file_hook("pre_tool_use.py", "Edit", p)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        self.assertIn("reference-solution", r.stderr)
        entry = self.last_log()
        self.assertEqual((entry["hook"], entry["file"], entry["decision"]), ("PreToolUse", p, "block:reference-solution"))
        self.assertEqual(entry["session"], "s1")
        self.assertIn("ts", entry)

    def test_blocked_reference_paths_for_every_write_tool(self):
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            for p in ("python/syslab/ratelimit/token_bucket.py", "python/syslab/clock.py"):
                with self.subTest(tool=tool, path=p):
                    self.assertEqual(self.run_file_hook("pre_tool_use.py", tool, p).returncode, 2)

    def test_blocked_path_given_relative_and_through_dotdot(self):
        event = {"tool_name": "Edit", "cwd": REPO, "tool_input": {"file_path": "python/tests/../syslab/cache/lru.py"}}
        r = self.run_script([sys.executable, os.path.join(HOOKS, "pre_tool_use.py")], event)
        self.assertEqual(r.returncode, 2)

    def test_blocked_network_import_in_a_test(self):
        bodies = (
            "import requests\n",
            "from urllib.request import urlopen\n",
            "x = urlopen('http://a')\n",
            "import os, socket\n",
            "import json, requests\n",
            "from urllib import request\n",
            "from urllib import parse, request\n",
            "from http import client\n",
            "import urllib.request as ur\n",
        )
        for body in bodies:
            with self.subTest(body=body):
                r = self.run_file_hook("pre_tool_use.py", "Write", "python/tests/test_new.py", {"content": body})
                self.assertEqual(r.returncode, 2)
                self.assertIn("no-network-in-tests", r.stderr)

    def test_blocked_network_import_added_by_multiedit(self):
        edits = [{"old_string": "a", "new_string": "import socket"}]
        r = self.run_file_hook("pre_tool_use.py", "MultiEdit", "python/tests/test_new.py", {"edits": edits})
        self.assertEqual(r.returncode, 2)

    def test_allowed_edit_of_a_new_module_and_its_test(self):
        for p in ("python/syslab/retry/backoff.py", "python/tests/test_backoff.py", "AGENTS.md", "exercises/cache.py"):
            with self.subTest(p):
                r = self.run_file_hook("pre_tool_use.py", "Edit", p, {"new_string": "x = 1"})
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                self.assertEqual(self.last_log()["decision"], "allow")

    def test_allowed_offline_test_and_network_words_outside_tests(self):
        for body in ("import threading\n", "import os, json\n", "from urllib import parse\n", "from http import HTTPStatus\n"):
            with self.subTest(body=body):
                r = self.run_file_hook("pre_tool_use.py", "Write", "python/tests/test_new.py", {"content": body})
                self.assertEqual(r.returncode, 0)
        r = self.run_file_hook("pre_tool_use.py", "Write", "python/demos/fetch.py", {"content": "import requests\n"})
        self.assertEqual(r.returncode, 0)

    def test_allowed_non_edit_tool(self):
        self.assertEqual(self.run_file_hook("pre_tool_use.py", "Read", "python/syslab/cache/lru.py").returncode, 0)


class GitGuardTests(HookCase):
    def run_bash(self, command):
        event = {"tool_name": "Bash", "session_id": "s1", "tool_input": {"command": command}}
        return self.run_script([os.path.join(HOOKS, "block-dangerous-git.sh")], event)

    def test_blocked_destructive_git(self):
        for cmd in ("git push origin main", "git push --force", "git reset --hard HEAD~1", "git clean -fd",
                    "git clean -df", "git clean -xdf", "git clean -xfd", "git clean --force", "git clean -n -f",
                    "git branch -D old", "git checkout .", "git checkout -- .", "git restore .",
                    "git restore --staged --worktree .", "git checkout . && ls",
                    "git checkout ./", "git checkout -- ./", "git checkout ./*", "git restore ./",
                    "git restore -- ./*", "git restore .\t", "git checkout .;ls", "(git restore .)",
                    'bash -c "git restore ."', "sh -c 'git checkout .'", "git checkout .>/dev/null",
                    "echo `git restore .`"):
            with self.subTest(cmd):
                r = self.run_bash(cmd)
                self.assertEqual(r.returncode, 2)
                self.assertIn("BLOCKED", r.stderr)
        self.assertEqual(self.last_log()["decision"], "block:dangerous-git")
        self.assertEqual(self.last_log()["session"], "s1")

    def test_allowed_ordinary_commands(self):
        for cmd in ("git status", "git diff", "git commit -m 'x'", "git checkout -b topic", "pytest -q",
                    "git clean -n", "git clean -dn", "git checkout main", "git restore src/a.py",
                    "git checkout .claude/settings.json", "git restore .github/workflows/hooks.yml"):
            with self.subTest(cmd):
                r = self.run_bash(cmd)
                self.assertEqual((r.returncode, r.stderr), (0, ""))


class PostToolUseTests(HookCase):
    def test_formats_only_the_touched_file(self):
        stub = self.stub("ruff", 'echo "$@" >> "$0.args"')
        r = self.run_file_hook("post_tool_use.py", "Write", "python/syslab/retry/x.py", FUND_HOOK_RUFF=stub)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        with open(stub + ".args") as fh:
            calls = [line.split() for line in fh.read().splitlines()]
        self.assertEqual(calls, [["format", "syslab/retry/x.py"]])
        self.assertEqual(self.last_log()["decision"], "formatted-clean")

    def test_ruff_crash_fails_open(self):
        stub = self.stub("ruff", "echo boom; exit 2")
        r = self.run_file_hook("post_tool_use.py", "Edit", "python/syslab/retry/x.py", FUND_HOOK_RUFF=stub)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertIn("warning", r.stderr)
        self.assertEqual(self.last_log()["decision"], "warn:tool-failed")

    def test_missing_tool_fails_open(self):
        r = self.run_file_hook("post_tool_use.py", "Edit", "python/syslab/retry/x.py", FUND_HOOK_RUFF="no-such-ruff")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_log()["decision"], "warn:tool-missing:ruff")

    def test_non_python_and_non_lab_files_are_skipped(self):
        stub = self.stub("ruff", "exit 1")
        for p in ("README.md", "exercises/tests/test_rate_limiter.py", "python/README.md"):
            with self.subTest(p):
                r = self.run_file_hook("post_tool_use.py", "Edit", p, FUND_HOOK_RUFF=stub)
                self.assertEqual((r.returncode, r.stdout), (0, ""))
                self.assertEqual(self.last_log()["decision"], "skip")


class RegisteredHookTests(HookCase):
    """Runs the command settings.json registers for a tool, the way Claude Code does: through a shell."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, ".claude", "settings.json")) as fh:
            cls.registry = json.load(fh)["hooks"]

    def registered(self, phase, tool):
        return [
            h["command"]
            for group in self.registry.get(phase, [])
            if re.fullmatch(group["matcher"], tool)
            for h in group["hooks"]
            if h["type"] == "command"
        ]

    def run_registered(self, phase, tool, tool_input, **env):
        commands = self.registered(phase, tool)
        self.assertEqual(len(commands), 1, f"{phase} {tool}: {commands}")
        event = {"tool_name": tool, "cwd": REPO, "session_id": "s1", "tool_input": tool_input}
        e = dict(os.environ, FUND_HOOK_LOG=self.logfile, CLAUDE_PROJECT_DIR=REPO, **env)
        return subprocess.run(commands[0], shell=True, input=json.dumps(event), capture_output=True, text=True, env=e)

    def test_reference_edit_is_stopped_for_every_write_tool(self):
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            with self.subTest(tool):
                path = os.path.join(REPO, "python/syslab/cache/lru.py")
                r = self.run_registered("PreToolUse", tool, {"file_path": path})
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("reference-solution", r.stderr)

    def test_allowed_edit_passes(self):
        path = os.path.join(REPO, "python/syslab/retry/backoff.py")
        r = self.run_registered("PreToolUse", "Edit", {"file_path": path})
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_destructive_git_is_stopped_and_ordinary_bash_passes(self):
        self.assertEqual(self.run_registered("PreToolUse", "Bash", {"command": "git push origin main"}).returncode, 2)
        self.assertEqual(self.run_registered("PreToolUse", "Bash", {"command": "git status"}).returncode, 0)

    def test_edits_are_formatted_after_the_call(self):
        stub = self.stub("ruff", 'echo "$@" >> "$0.args"')
        path = os.path.join(REPO, "python/syslab/retry/x.py")
        for tool in ("Edit", "Write", "MultiEdit"):
            with self.subTest(tool):
                r = self.run_registered("PostToolUse", tool, {"file_path": path}, FUND_HOOK_RUFF=stub)
                self.assertEqual(r.returncode, 0, r.stderr)
        with open(stub + ".args") as fh:
            self.assertEqual(fh.read().splitlines(), ["format syslab/retry/x.py"] * 3)

    def test_read_tools_trigger_no_hook(self):
        self.assertEqual(self.registered("PreToolUse", "Read"), [])
        self.assertEqual(self.registered("PostToolUse", "Read"), [])


if __name__ == "__main__":
    unittest.main()
