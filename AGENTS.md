# Fundamentals lab

Systems-fundamentals lab for interview prep. Python 3.12, standard library at runtime.

## Two parts, two rules

- `python/` (package `syslab`): agent-built reference implementations (LRU/TTL cache, token bucket,
  sliding-window limiter), written to be read and broken.
- `exercises/`: the owner's hand-written rate limiter and LRU/TTL cache. AI reviews, never writes:
  review comments, questions and test ideas only, no solution code, no edits to the owner's tests.

`python/tests/domain/` holds the tests of the cases the owner blessed. Agents never edit it (the PreToolUse
hook blocks it); a failing case is filed as a bug.

## Pointers

- Before touching `python/`: [python/README.md](python/README.md) (layout, setup), then the README of
  the part you change ([cache](python/syslab/cache/README.md), [ratelimit](python/syslab/ratelimit/README.md)).
  Each holds the failure-mode and trade-off tables the tests pin.
- Before touching `exercises/`: [exercises/README.md](exercises/README.md).
- Rules per area load by path when you touch a matching file: `.claude/rules/` (cache, ratelimit,
  python-tests, exercises). Read the matching one before reviewing or changing that area.
- Before naming anything or answering "what is X": [GLOSSARY.md](GLOSSARY.md). Use its terms and skip the
  ones marked _Avoid_.

## Run a module and its failure injection

From `python/` after `pip install -e ".[dev]"`:

```sh
pytest tests/test_lru.py                                     # one module's tests
python demos/cache_demo.py --switch wrong-victim             # one failure switch; --help lists them
python demos/ratelimit_demo.py --switch outage --fail closed
```

A failure switch turns on one plausible bug (a single-method subclass in `syslab/cache/faults.py`, a
`SkewedClock`, a `FlakyLimiter`) so its effect can be observed, then read in the test that pins it.

## Gotchas

- Time enters through `clock=` (default `syslab.clock.monotonic`). Tests drive `ManualClock`; wall time
  breaks the TTL and refill tests.
- A new part mirrors the existing ones: a package under `python/syslab/`, a README with failure modes
  and trade-offs, a test file, a demo switch.
- CI runs from each folder (`python/`, `exercises/`), so run tools from there too. The `harness` job runs
  from the repo root.

## Harness

`scripts/harness/check_instructions.py` fails when always-loaded instructions reach 100 lines, a link
here is dead, or a rule in `.claude/rules/` has no live `paths:` filter; `tests/harness/run.sh` proves
that gate in both directions. Detail goes in the folder it concerns, linked from here.
Outer loop (per-session retro, cross-session attribution script): [docs/harness/outer-loop.md](docs/harness/outer-loop.md).
Hooks in `.claude/hooks/`: Infinitary runs the PreToolUse and PostToolUse ones once turned on in its Settings, each
as a lone copy, so they import nothing from beside themselves. Stop hooks do not run under Infinitary: CI is the
red-run gate there, and `stop_check.py` is for Claude Code sessions opened by hand.
