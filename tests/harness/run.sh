#!/usr/bin/env bash
# Runs the harness tests: each gate in both directions (a blocked case and an allowed case). Stdlib only, no network.
set -euo pipefail
exec python3 -m unittest discover -v -s "$(dirname "${BASH_SOURCE[0]}")" -p 'test_*.py'
