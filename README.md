# fundamentals

Systems fundamentals lab: agent-built Python reference implementations with failure-injection switches.

Small reference implementations of classic interview systems, written to be read and broken: an LRU cache with per-entry TTL and a cache-aside write path, token-bucket and sliding-window rate limiters, retry with backoff, an idempotent job queue, sharding with consistent hashing, async Python pitfalls and an LLM gateway. Each part has tests, a benchmark and switches that turn on one plausible bug. It is a study lab, not a library to depend on: the runtime uses the Python standard library only. The [vision](VISION.md) says what belongs here and what does not. The [`exercises/`](exercises/README.md) folder holds the owner's hand-written solutions; AI reviews them and never writes them.

## Install

Python 3.12 or later.

```bash
cd python
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```

The full local gate, the same commands CI runs, is `scripts/check.sh` from the repository root after the install above.

## Usage

```bash
cd python
python demos/ratelimit_demo.py --switch outage --fail closed
```

`--help` on any demo lists its failure switches. Each part's README under [`python/`](python/README.md) holds its failure-mode and trade-off tables; the repository's own harness notes are in [`docs/harness/`](docs/harness/outer-loop.md).

## Status

| Capability | Tier |
| --- | --- |
| LRU cache with per-entry TTL and cache-aside write path | experimental |
| Token-bucket and sliding-window rate limiters | experimental |
| Retry with backoff | experimental |
| Idempotent job queue | experimental |
| Sharding with consistent hashing | experimental |
| Async Python pitfalls | experimental |
| LLM gateway: routing, fallback, token quotas, batching, tracing | experimental |
| Exercises: the owner's hand-written solutions, reviewed by AI | experimental |

## Contributing

Ask questions in [the issues](https://github.com/dsdevq/fundamentals/issues). Pull requests are accepted; see the [contributing guide](https://github.com/dsdevq/.github/blob/main/CONTRIBUTING.md) and the [code of conduct](https://github.com/dsdevq/.github/blob/main/CODE_OF_CONDUCT.md).

## License

[MIT](LICENSE) © Denys Sychov
