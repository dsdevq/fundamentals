---
paths:
  - "python/tests/**"
---

# Tests in the lab

- A test pins one behaviour a reader should be able to predict, named for that behaviour
  (`test_ttl_boundary_alive_just_before_expired_exactly_at`), not for the method it calls.
- Every failure injected by a demo has a test that fails if the failure stops biting: the faulty variant
  loses where the correct one wins, and the part README's switch table names it. `tests/test_demos.py`
  only checks that each switch still shows the outcome its README quotes.
- Tests are offline. A fake or a `ManualClock` replaces anything that would touch the network or the clock.
- Never edit `python/tests/domain/`: one test per case the owner blessed, numbered as in the blessed list, with
  expected values typed from it. The PreToolUse hook blocks edits there. When one fails, file a bug; only the owner
  changes a case. New agent-written tests go in `python/tests/`.
