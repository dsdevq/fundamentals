# Outer loop

The hooks and gates (exercises 3, 4, 6) act inside a session. The outer loop measures them across
sessions: which findings recur, which hooks fire, which mechanisms earned their keep. Deterministic part:
`scripts/harness/attribution.py`. Judgement part: the owner, reading its JSON. Nothing here decides.

## Where the hooks run

- In a Claude Code session opened by hand, `.claude/settings.json` registers all four hooks.
- Under Infinitary, crew sessions load no `.claude/settings.json`. Infinitary runs the three `PreToolUse` and
  `PostToolUse` hooks itself, each once the owner turns it on in Settings, from a kept copy of the file alone.
  So each of the three scripts is self-contained, and a changed one keeps running as its old copy until the
  owner turns it on again.
- Stop hooks do not run under Infinitary. There CI is the gate for a red run; `stop_check.py` stays for
  sessions opened by hand.
- `post_tool_use.py` formats only where `ruff` is on the `PATH`; elsewhere it logs `warn:tool-missing:ruff`.

Every hook appends to one log outside the working copy, so it outlives the worktree a session ran in:
`$FUND_HOOK_LOG` when set, else `${XDG_STATE_HOME:-~/.local/state}/fundamentals-harness/hooks.log.jsonl`.

## Per session: the retro step

At the end of each working session, before closing it, answer in five lines (Pocock's `retro` skill is
not installed here, so this is its approach applied by hand):

1. Where did the agent get stuck, retry, or get corrected?
2. Was a rule, hook or gate missing, or present and ignored? Name which.
3. Did a hook block something it should have allowed (false positive)?
4. Did a rule load that nothing in the session used (harness load)?
5. One change to propose: new mechanism, tighter rule, or prune.

Write the answers where the next session or the owner will read them (the PR body or a comment on #7).
A pattern seen in two retros is a defect class; the script counts the same thing from the logs.

## Per window: the script

```sh
python3 scripts/harness/attribution.py --window 10 --sessions 10 --out summary.json
```

- Reads the hook log from the path above; pass `--hooks-log` (more than once to merge files) to read others,
  such as a checkout's older `.claude/hooks.log.jsonl` or another computer's log.
- Where `~/.no-mistakes/state.sqlite` exists it is read read-only, with `review.log`, `push.log`, `rebase.log`
  per run (never `test.log`). The state is optional: without it the JSON has the hook counts, no runs and a
  warning. A missing `--state-dir` named on the command line is an error.
- Writes one JSON: findings by owner class (disposition, gate_error, decomposition, harness_load),
  recurrence per defect class, review rounds per run, hook fires and blocks per hook and per session,
  rebase conflicts. No model call, no network; finding text is classified but never emitted.
- `--window N` takes the latest N runs, or the first N after `--since-ts`. `--sessions N` lists the first
  N hook-log sessions by first timestamp. Fewer than N is reported as fewer, never padded.

Metric of record: recurrence per class and rounds per run, not the raw findings count. Owner classes are
assigned mechanically (`classify_owner`): a first cut for a human to read.

## First run

`docs/harness/first-run.json`: window 10 over this repo's no-mistakes runs, hook logs merged from the
exercise 4 and 6 fresh-session proofs plus the local log. At the time of the run the repo had 5 runs and 3
hook-log sessions, so both caps cover everything that exists, not 10 of each. Re-run when more exist.

## Prune

A mechanism with no fire and no incident over two windows is a candidate to remove: the owner decides,
and the removal is a PR like any other. The N=2 extraction into a shared harness kit happens when this
copy of the script and finance-sentry's agree; the constants that differ are `LINKED_ONLY_DOCS`,
`CLASS_RULES` and `--repo-match`.
