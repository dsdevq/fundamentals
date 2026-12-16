"""Both-direction tests for the Claude Code hooks: one blocked and one allowed case per hook.

Run: tests/hooks/run.sh
"""

import json
import os
import re
import shutil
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
        if "CLAUDE_PROJECT_DIR" not in env:
            e.pop("CLAUDE_PROJECT_DIR", None)
        return subprocess.run(argv, input=json.dumps(event), capture_output=True, text=True, env=e)

    def git_repo(self, branch):
        """A working copy shaped like a task's: cloned state with origin/HEAD on main, checked out on `branch`."""
        root = os.path.realpath(os.path.join(self.tmp.name, "work-" + branch.replace("/", "-")))
        os.makedirs(root)

        def git(*args):
            subprocess.run(["git", "-C", root, *args], check=True, capture_output=True)

        git("init", "-q", "-b", "main")
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "base")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        if branch != "main":
            git("checkout", "-q", "-b", branch)
        return root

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

    def test_blocked_edit_of_an_owner_blessed_domain_test(self):
        """fundamentals#7, exercise 5: agents never edit python/tests/domain/."""
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            for p in ("python/tests/domain/test_domain_cache.py", "python/tests/domain/conftest.py"):
                with self.subTest(tool=tool, path=p):
                    r = self.run_file_hook("pre_tool_use.py", tool, p)
                    self.assertEqual(r.returncode, 2)
                    self.assertIn("owner-blessed-tests", r.stderr)
                    self.assertEqual(self.last_log()["decision"], "block:owner-blessed-tests")

    def test_allowed_edit_of_a_test_beside_the_owner_blessed_folder(self):
        """fundamentals#7, exercise 5: the lock is that folder only; the agent's own tests stay editable."""
        for p in ("python/tests/test_domain_switch.py", "python/tests/test_lru.py", "python/tests/domain_helpers.py"):
            with self.subTest(p):
                r = self.run_file_hook("pre_tool_use.py", "Edit", p, {"new_string": "x = 1"})
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                self.assertEqual(self.last_log()["decision"], "allow")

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
    """fundamentals#7: destructive git stays blocked, and an agent can push its own branch."""

    def setUp(self):
        super().setUp()
        self.topic = self.git_repo("inf/topic")

    def run_bash(self, command, cwd=None):
        event = {"tool_name": "Bash", "session_id": "s1", "cwd": cwd or self.topic, "tool_input": {"command": command}}
        return self.run_script([os.path.join(HOOKS, "block-dangerous-git.sh")], event)

    def assert_blocked(self, commands, cwd=None):
        for cmd in commands:
            with self.subTest(cmd):
                r = self.run_bash(cmd, cwd)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("BLOCKED", r.stderr)

    def assert_allowed(self, commands, cwd=None):
        for cmd in commands:
            with self.subTest(cmd):
                r = self.run_bash(cmd, cwd)
                self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_blocked_force_pushes(self):
        self.assert_blocked((
            "git push --force", "git push -f origin inf/topic", "git push -uf origin inf/topic",
            "git push origin inf/topic --force", "git push --force-with-lease origin inf/topic",
            "git push --force-with-lease=inf/topic:abc123 origin inf/topic", "git push origin +inf/topic",
            "git push origin +HEAD:refs/heads/inf/topic", "bash -c 'git push -f origin inf/topic'",
        ))

    def test_blocked_pushes_to_main(self):
        self.assert_blocked((
            "git push origin main", "git push origin master", "git push -u origin main", "git push origin HEAD:main",
            "git push origin inf/topic:refs/heads/main", "git push origin inf/topic main", "git -C . push origin main",
            "git add -A && git push origin main", "git push origin main 2>&1 | tail -3", "(git push origin main)",
            "echo \"$(git push origin main)\"", "git push --repo=origin main",
        ))

    def test_blocked_implicit_push_while_on_main(self):
        main = self.git_repo("main")
        self.assert_blocked(("git push", "git push origin", "git push origin HEAD", "git push -u origin HEAD"), main)
        self.assert_blocked((f"cd {main} && git push", f"git -C {main} push"))

    def test_blocked_implicit_push_of_a_branch_that_tracks_main(self):
        subprocess.run(["git", "-C", self.topic, "config", "branch.inf/topic.merge", "refs/heads/main"], check=True)
        self.assert_blocked(("git -c push.default=upstream push",))

    def test_blocked_pushes_whose_target_is_wider_or_unreadable(self):
        self.assert_blocked((
            "git push --all", "git push --mirror origin", "git push origin :inf/topic", "git push --delete origin inf/topic",
            "git push -d origin inf/topic", "git push --prune origin", "git push origin $BRANCH",
            "git push origin 'refs/heads/*:refs/heads/*'", 'cd "$SOMEWHERE" && git push', "git push origin 'unclosed",
        ))

    def test_allowed_pushes_of_a_non_default_branch(self):
        self.assert_allowed((
            "git push", "git push origin", "git push origin HEAD", "git push -u origin inf/topic",
            "git push --set-upstream origin inf/topic", "git push origin inf/topic 2>&1 | tail -3",
            "git push origin HEAD:refs/heads/tmp/check-overlay", "git push --dry-run origin HEAD",
            "git commit -m 'x' && git push", "git push origin fix/main-menu", "git push -o ci.skip origin inf/topic",
        ))

    def test_allowed_push_is_judged_by_the_branch_of_the_directory_it_runs_in(self):
        main = self.git_repo("main")
        self.assert_allowed((f"cd {self.topic} && git push", f"git -C {self.topic} push"), main)

    def test_blocked_reset_hard(self):
        self.assert_blocked(("git reset --hard", "git reset --hard HEAD~1", "git fetch && git reset --hard origin/main"))

    def test_blocked_forced_clean(self):
        self.assert_blocked(("git clean -fd", "git clean -df", "git clean -xdf", "git clean -xfd", "git clean --force",
                             "git clean -n -f"))

    def test_blocked_branch_capital_d(self):
        self.assert_blocked(("git branch -D old",))

    def test_blocked_whole_tree_checkout(self):
        self.assert_blocked(("git checkout .", "git checkout -- .", "git checkout . && ls", "git checkout ./",
                             "git checkout -- ./", "git checkout ./*", "sh -c 'git checkout .'", "git checkout .;ls",
                             "git checkout .>/dev/null"))

    def test_blocked_whole_tree_restore(self):
        self.assert_blocked(("git restore .", "git restore --staged --worktree .", "git restore ./", "git restore -- ./*",
                             "git restore .\t", "(git restore .)", 'bash -c "git restore ."', "echo `git restore .`"))

    def test_a_block_is_logged_with_its_session(self):
        self.run_bash("git push origin main")
        entry = self.last_log()
        self.assertEqual((entry["hook"], entry["decision"], entry["session"]), ("PreToolUse", "block:dangerous-git", "s1"))

    def test_allowed_ordinary_commands(self):
        self.assert_allowed(("git status", "git diff", "git commit -m 'x'", "git checkout -b topic", "pytest -q",
                             "git clean -n", "git clean -dn", "git checkout main", "git restore src/a.py",
                             "git checkout .claude/settings.json", "git restore .github/workflows/hooks.yml",
                             "git stash push -m wip", "git log --oneline main"))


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


class LoneCopyTests(HookCase):
    """fundamentals#7: Infinitary runs a kept copy of each hook file, alone, in a folder outside the repository.

    The repository under test is a throwaway one, so a hook that found its repository from __file__ would fail.
    """

    def setUp(self):
        super().setUp()
        self.work = self.git_repo("inf/topic")
        self.elsewhere = os.path.join(self.tmp.name, "elsewhere")
        os.makedirs(self.elsewhere)

    def run_copy(self, script, event, project_dir=None, **env):
        kept = os.path.join(self.tmp.name, "kept", "0123abcd")
        os.makedirs(kept, exist_ok=True)
        copy = shutil.copy2(os.path.join(HOOKS, script), kept)
        self.assertEqual(os.listdir(kept), [script])
        argv = [sys.executable, copy] if script.endswith(".py") else [copy]
        e = dict(os.environ, FUND_HOOK_LOG=self.logfile, **env)
        e.pop("CLAUDE_PROJECT_DIR", None)
        if project_dir:
            e["CLAUDE_PROJECT_DIR"] = project_dir
        return subprocess.run(argv, input=json.dumps(event), capture_output=True, text=True, env=e, cwd=self.elsewhere)

    def edit(self, rel, cwd):
        return {"tool_name": "Edit", "cwd": cwd, "session_id": "s1", "tool_input": {"file_path": os.path.join(self.work, rel)}}

    def test_pre_tool_use_blocks_from_the_events_cwd(self):
        sub = os.path.join(self.work, "python")
        os.makedirs(sub)
        for cwd in (self.work, sub):
            with self.subTest(cwd=cwd):
                r = self.run_copy("pre_tool_use.py", self.edit("python/syslab/cache/lru.py", cwd))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("reference-solution", r.stderr)

    def test_pre_tool_use_blocks_from_claude_project_dir(self):
        r = self.run_copy("pre_tool_use.py", self.edit("python/syslab/clock.py", self.elsewhere), project_dir=self.work)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_pre_tool_use_allows(self):
        r = self.run_copy("pre_tool_use.py", self.edit("python/syslab/retry/backoff.py", self.work), project_dir=self.work)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(self.last_log()["decision"], "allow")

    def bash(self, command):
        return {"tool_name": "Bash", "cwd": self.work, "session_id": "s1", "tool_input": {"command": command}}

    def test_git_guard_blocks(self):
        r = self.run_copy("block-dangerous-git.sh", self.bash("git push origin main"), project_dir=self.work)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_git_guard_allows(self):
        r = self.run_copy("block-dangerous-git.sh", self.bash("git push -u origin HEAD"), project_dir=self.work)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_post_tool_use_formats_a_lab_file_in_the_events_repository(self):
        os.makedirs(os.path.join(self.work, "python"))
        stub = self.stub("ruff", 'echo "$PWD $@" >> "$0.args"')
        r = self.run_copy("post_tool_use.py", self.edit("python/syslab/retry/x.py", self.work), FUND_HOOK_RUFF=stub)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(stub + ".args") as fh:
            self.assertEqual(fh.read(), os.path.join(self.work, "python") + " format syslab/retry/x.py\n")

    def test_post_tool_use_leaves_a_file_outside_the_lab_alone(self):
        stub = self.stub("ruff", 'echo "$@" >> "$0.args"')
        r = self.run_copy("post_tool_use.py", self.edit("exercises/x.py", self.work), project_dir=self.work, FUND_HOOK_RUFF=stub)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertFalse(os.path.exists(stub + ".args"))
        self.assertEqual(self.last_log()["decision"], "skip")


class LogLocationTests(HookCase):
    """fundamentals#7: the log outlives the working copy an agent ran in; FUND_HOOK_LOG still overrides."""

    def setUp(self):
        super().setUp()
        self.work = self.git_repo("inf/topic")
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.home)

    def cases(self):
        edit = {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.work, "README.md")}}
        push = {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}}
        yield "pre_tool_use.py", [sys.executable, os.path.join(HOOKS, "pre_tool_use.py")], edit
        yield "post_tool_use.py", [sys.executable, os.path.join(HOOKS, "post_tool_use.py")], edit
        yield "block-dangerous-git.sh", [os.path.join(HOOKS, "block-dangerous-git.sh")], push
        yield "stop_check.py", [sys.executable, os.path.join(HOOKS, "stop_check.py")], {"stop_hook_active": True}

    def logged(self, expected, **env):
        for name, argv, event in self.cases():
            with self.subTest(name):
                e = {k: v for k, v in os.environ.items() if k not in ("FUND_HOOK_LOG", "XDG_STATE_HOME", "CLAUDE_PROJECT_DIR")}
                e.update(HOME=self.home, **env)
                event = dict(event, cwd=self.work, session_id=name)
                subprocess.run(argv, input=json.dumps(event), capture_output=True, text=True, env=e)
                with open(expected) as fh:
                    self.assertEqual(json.loads(fh.read().splitlines()[-1])["session"], name)

    def test_default_is_under_the_home_state_folder(self):
        self.logged(os.path.join(self.home, ".local", "state", "fundamentals-harness", "hooks.log.jsonl"))

    def test_xdg_state_home_is_honoured(self):
        state = os.path.join(self.tmp.name, "xdg")
        self.logged(os.path.join(state, "fundamentals-harness", "hooks.log.jsonl"), XDG_STATE_HOME=state)

    def test_fund_hook_log_overrides(self):
        path = os.path.join(self.tmp.name, "override.jsonl")
        self.logged(path, FUND_HOOK_LOG=path)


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
