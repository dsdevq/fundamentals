---
paths:
  - "python/tests/**"
---

# Tests in the lab

- A test pins one behaviour a reader should be able to predict, named for that behaviour
  (`test_ttl_boundary_alive_just_before_expired_exactly_at`), not for the method it calls.
- Time moves only through `ManualClock` (`advance`, `set`) and `SkewedClock.skew`. A test that waits on
  real time is a defect.
- Every failure injected by a demo has a test that fails if the failure stops biting: the faulty variant
  loses where the correct one wins. `tests/test_demos.py` only proves the switch runs.
- Tests are offline. A fake or a `ManualClock` replaces anything that would touch the network or the clock.
