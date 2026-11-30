#!/bin/bash
# PreToolUse on Bash: block destructive git commands (exit 2 and a reason on stderr).
# From Matt Pocock's git-guardrails-claude-code skill, with one adaptation: each block is also
# logged to the hook log (FUND_HOOK_LOG or .claude/hooks.log.jsonl) so the outer loop can count it.
# Pushing is the pipeline's job (no-mistakes), so `git push` stays on the list.

INPUT=$(cat)
COMMAND=$(echo "$INPUT" | jq -r '.tool_input.command // ""')
SESSION=$(echo "$INPUT" | jq -r '.session_id // ""')
LOG="${FUND_HOOK_LOG:-$(dirname "$0")/../hooks.log.jsonl}"

DANGEROUS_PATTERNS=(
  "git push"
  "git reset --hard"
  "git clean( +-[a-zA-Z]+)* +(-[a-zA-Z]*f|--force)"
  "git branch -D"
  "git checkout( +--)? +\.([[:space:]/;&|)]|$)"
  "git restore( +--?[a-zA-Z-]+)* +\.([[:space:]/;&|)]|$)"
  "push --force"
  "reset --hard"
)

for pattern in "${DANGEROUS_PATTERNS[@]}"; do
  if echo "$COMMAND" | grep -qE "$pattern"; then
    jq -nc --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" --arg session "$SESSION" --arg file "$pattern" \
      '{ts: $ts, session: $session, hook: "PreToolUse", file: $file, decision: "block:dangerous-git"}' \
      >>"$LOG" 2>/dev/null
    echo "BLOCKED: '$COMMAND' matches dangerous pattern '$pattern'. The user has prevented you from doing this." >&2
    exit 2
  fi
done

exit 0
