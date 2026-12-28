# Fundamentals lab

## What this is

Systems-fundamentals lab for interview prep: standard-library Python reference implementations, written to be read and broken, plus the owner's hand-written solutions. Python 3.12. What belongs here, and what does not: [VISION.md](VISION.md).

## Commands

```sh
scripts/check.sh                                              # the full gate: what CI runs
cd python && pip install -e ".[dev]"                          # setup, once per venv
git config core.hooksPath .githooks                           # setup, once per clone: runs the gate before each commit
pytest tests/test_lru.py                                      # one module's tests
python demos/cache_demo.py --switch wrong-victim              # one failure switch; --help lists them
python demos/ratelimit_demo.py --switch outage --fail closed
```

CI runs from each folder (`python/`, `exercises/`); the `harness` job runs from the repo root.
`scripts/check.sh` expects the dev install above to be on the path.

## Where truth lives

- `python/` (package `syslab`): [python/README.md](python/README.md) for layout and setup, then the README of the part you change: [cache](python/syslab/cache/README.md), [ratelimit](python/syslab/ratelimit/README.md), [gateway](python/syslab/gateway/README.md). Each holds the failure-mode and trade-off tables the tests pin.
- `exercises/`: [exercises/README.md](exercises/README.md). AI reviews, never writes.
- Vocabulary: [CONTEXT.md](CONTEXT.md). Use its terms and skip the ones marked _Avoid_.
- Rules per area load by path when you touch a matching file: `.claude/rules/` (cache, ratelimit, python-tests, exercises).
- The owner's blessed cases live in `python/tests/domain/`; the PreToolUse hook blocks agent edits there, and a failing case is filed as a bug, worked through the `fix-a-defect` skill.

## Held paths

None. No path here waits for the owner's click. `python/tests/domain/` is never edited by an agent, so it does not reach a merge.

## Gotchas

- Time enters through `clock=` (default `syslab.clock.monotonic`). Tests drive `ManualClock`; wall time breaks the TTL and refill tests.
- A new part mirrors the existing ones: a package under `python/syslab/`, a README with failure modes and trade-offs, a test file, a demo switch.
- A failure switch turns on one plausible bug (a single-method subclass in `syslab/cache/faults.py`, a `SkewedClock`, a `FlakyLimiter`) so its effect can be observed, then read in the test that pins it.

## Harness

`scripts/harness/check_instructions.py` fails when always-loaded instructions reach 100 lines, a link here is dead, or a rule in `.claude/rules/` has no live `paths:` filter; `tests/harness/run.sh` proves that gate in both directions. Detail goes in the folder it concerns. Outer loop (per-session retro, cross-session attribution script): [docs/harness/outer-loop.md](docs/harness/outer-loop.md).

Hooks in `.claude/hooks/`: Infinitary runs the PreToolUse and PostToolUse ones once turned on in its Settings, each as a lone copy, so they import nothing from beside themselves. Stop hooks do not run under Infinitary, so its gates run from `.githooks/pre-commit` (enabled by the setup line above) before each commit, and CI runs them again after the push. `stop_check.py` is for Claude Code sessions opened by hand.
