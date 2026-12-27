# Fundamentals vision

## Purpose

Fundamentals is the lab where the owner learns how backend and AI-serving systems work and fail, for interview loops through April 2027. Agents build each part as small, offline, standard-library Python with tests, a benchmark and failure switches. The owner predicts, runs, breaks and explains each part without AI. Each part's README holds the failure-mode and trade-off tables, and each switch has a predict-first row that names the test pinning its outcome.

## Who it serves

- The owner, studying for interviews: each part is read, predicted, broken and explained by hand.
- Anyone reading the repository to see how a classic system fails and which switch shows it.

It is not a library for other projects to depend on, and not a showcase.

## Accepts

- A part that serves a learning-roadmap session goal that no outside simulator covers.
- Changes that keep existing parts true to their tests, switches and README tables.
- The parts planned below, built in order.

## Resists

- A part that an outside simulator already covers for the owner's roadmap.
- Runtime dependencies beyond the Python standard library, and anything that needs a network or a running service to demonstrate.
- AI-written solutions in [`exercises/`](exercises/README.md), where AI only reviews.

## Success

- Every topic the lab serves has a part.
- Every failure switch has a predict-first row and a test that pins its outcome.

## Parts to add, in build order

1. **LLM gateway** (built: [`python/syslab/gateway/`](python/syslab/gateway/README.md)): routing, fallback, token quotas and batching, against fake model backends on the lab's clock.
2. **Consistent hashing**: a ring with virtual nodes, and resharding. Built as `syslab/sharding/`.
3. **Async Python pitfalls**: a blocked event loop, a lost await, and no backpressure, with standard `asyncio` and fake I/O. Built as `syslab/async_pitfalls/`.

Each new part mirrors the existing ones and reuses the lab's rate limiter, retry and cache unchanged.
