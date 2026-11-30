#!/usr/bin/env bash
# Runs the Claude Code hook tests: a blocked and an allowed case per hook. Needs python3 and jq; no model call, no network.
set -euo pipefail
exec python3 -m unittest discover -v -s "$(dirname "${BASH_SOURCE[0]}")" -p 'test_*.py'
