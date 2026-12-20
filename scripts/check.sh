#!/usr/bin/env bash
# The full local gate: the same commands as the python, exercises, harness and hooks jobs in
# .github/workflows. Run after `pip install -e ".[dev]"` in python/, from any directory.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

(
  cd "$root/python"
  ruff check .
  ruff format --check .
  mypy
  pytest
  pytest -v tests/test_domain_switch.py
)

(
  cd "$root/exercises"
  if ls tests/test_*.py >/dev/null 2>&1; then
    pytest
  else
    echo "no exercises tests yet"
  fi
)

cd "$root"
python3 scripts/harness/check_instructions.py
tests/harness/run.sh
tests/hooks/run.sh
