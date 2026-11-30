# Outer loop

The hooks and gates (exercises 3, 4, 6) act inside a session. The outer loop measures them across
sessions: which findings recur, which hooks fire, which mechanisms earned their keep. Deterministic part:
`scripts/harness/attribution.py`. Judgement part: the owner, reading its JSON. Nothing here decides.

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
python3 scripts/harness/attribution.py --window 10 --sessions 10 \
  --hooks-log .claude/hooks.log.jsonl --out docs/harness/first-run.json
```

- Reads `~/.no-mistakes/state.sqlite` read-only, `review.log`, `push.log`, `rebase.log` per run (never
  `test.log`), and the hook log (`.claude/hooks.log.jsonl`, git-ignored, local to each checkout; pass
  `--hooks-log` more than once to merge logs).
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
