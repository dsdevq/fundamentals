#!/bin/bash
# PreToolUse on Bash: block destructive git commands (exit 2 and a reason on stderr).
# From Matt Pocock's git-guardrails-claude-code skill, with two adaptations: each block is logged to
# the hook log so the outer loop can count it, and a push is read argument by argument, because an
# agent has to push its own branch while force pushes and pushes to the default branch stay blocked.
# Infinitary runs a kept copy of this file alone: it reads nothing from beside itself, and the
# repository comes from the event's cwd or CLAUDE_PROJECT_DIR.

INPUT=$(cat)
COMMAND=$(echo "$INPUT" | jq -r '.tool_input.command // ""')
SESSION=$(echo "$INPUT" | jq -r '.session_id // ""')
CWD=$(echo "$INPUT" | jq -r '.cwd // ""')
CWD="${CWD:-${CLAUDE_PROJECT_DIR:-$PWD}}"
LOG="${FUND_HOOK_LOG:-${XDG_STATE_HOME:-$HOME/.local/state}/fundamentals-harness/hooks.log.jsonl}"

block() {
  mkdir -p "$(dirname "$LOG")" 2>/dev/null
  jq -nc --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" --arg session "$SESSION" --arg file "$1" \
    '{ts: $ts, session: $session, hook: "PreToolUse", file: $file, decision: "block:dangerous-git"}' \
    2>/dev/null >>"$LOG"
  echo "BLOCKED: '$COMMAND' $2. The user has prevented you from doing this." >&2
  exit 2
}

DANGEROUS_PATTERNS=(
  "git reset --hard"
  "git clean( +-[a-zA-Z]+)* +(-[a-zA-Z]*f|--force)"
  "git branch -D"
  "git checkout( +--)? +\.($|[^A-Za-z0-9_-])"
  "git restore( +--?[a-zA-Z-]+)* +\.($|[^A-Za-z0-9_-])"
  "reset --hard"
)

for pattern in "${DANGEROUS_PATTERNS[@]}"; do
  if echo "$COMMAND" | grep -qE "$pattern"; then
    block "$pattern" "matches dangerous pattern '$pattern'"
  fi
done

[[ "$COMMAND" == *push* ]] || exit 0

# Prints why a push in the command is refused, or nothing.
read -r -d '' PUSH_CHECK <<'PY'
import os, re, shlex, subprocess, sys

PUNCT = "();<>|&`\n"
VALUE_OPTS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
FORCE = ("--force", "--force-with-lease", "--force-if-includes")
WIDE = {"--mirror": "mirrors every ref", "--all": "pushes every branch", "--branches": "pushes every branch",
        "--delete": "deletes a remote ref", "--prune": "deletes remote refs"}


class Refused(Exception):
    pass


def git_out(where, *args):
    if where is None:
        return None
    try:
        r = subprocess.run(["git", "-C", where, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def protected(where):
    names = {"main", "master"}
    head = git_out(where, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head and "/" in head:
        names.add(head.split("/", 1)[1])
    return names


def short(ref):
    for prefix in ("refs/heads/", "heads/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def current(where):
    branch = git_out(where, "symbolic-ref", "--short", "HEAD")
    if not branch:
        raise Refused("pushes a branch this hook cannot name; push it by name: git push origin <branch>")
    return branch


def check_push(args, where, config):
    names, positional, repo_given, tags_only, i = protected(where), [], False, False, 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            positional += args[i:]
            break
        if a.startswith("--"):
            opt = a.split("=", 1)[0]
            if len(opt) >= 5 and any(f.startswith(opt) for f in FORCE):
                raise Refused("is a force push")
            for wide, why in WIDE.items():
                if len(opt) >= 5 and wide.startswith(opt):
                    raise Refused(why)
            repo_given = repo_given or opt == "--repo"
            tags_only = tags_only or opt == "--tags"
            if a in VALUE_OPTS:
                i += 1
        elif a.startswith("-") and len(a) > 1:
            for n, flag in enumerate(a[1:], 2):
                if flag == "o":
                    i += n == len(a)
                    break
                if flag == "f":
                    raise Refused("is a force push")
                if flag == "d":
                    raise Refused("deletes a remote ref")
        else:
            positional.append(a)
    refspecs = positional if repo_given else positional[1:]
    if not refspecs:
        if tags_only:
            return
        branch = current(where)
        if branch in names:
            raise Refused(f"pushes to {branch}")
        default = config.get("push.default") or git_out(where, "config", "push.default")
        if default == "matching":
            raise Refused("pushes every matching branch")
        merge = short(git_out(where, "config", f"branch.{branch}.merge") or "")
        if default in ("upstream", "tracking") and merge in names:
            raise Refused(f"pushes to {merge}")
    skip = False
    for spec in refspecs:
        if skip or spec == "tag":
            skip = not skip
            continue
        if spec.startswith("+"):
            raise Refused("is a force push")
        if any(c in spec for c in "$*{"):
            raise Refused("pushes to a ref this hook cannot read; name the branch literally")
        src, colon, dst = spec.partition(":")
        if colon and not src:
            raise Refused("deletes a remote ref or pushes every matching branch")
        dst = dst or src
        if dst in ("HEAD", "@"):
            dst = current(where)
        if short(dst) in names:
            raise Refused(f"pushes to {short(dst)}")


def simple_commands(text):
    lex = shlex.shlex(text, posix=True, punctuation_chars=PUNCT)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    words, redirect = [], False
    for tok in lex:
        if tok and all(c in PUNCT for c in tok):
            if ("<" in tok or ">" in tok) and not any(c in tok for c in ";|()`\n"):
                redirect = True
                continue
            yield words
            words, redirect = [], False
        elif redirect:
            redirect = False
        else:
            words.append(tok)
    yield words


def scan(text, where):
    for words in simple_commands(text.replace("\\\n", " ")):
        if words[:1] == ["cd"]:
            target = words[1] if len(words) == 2 else "~"
            literal = where is not None and target != "-" and "$" not in target
            where = os.path.join(where, os.path.expanduser(target)) if literal else None
            continue
        for n, word in enumerate(words):
            inline = n > 0 and (re.fullmatch(r"-[a-z]*c", words[n - 1]) or words[0] == "eval")
            if (inline or "$(" in word or "`" in word) and re.search(r"\s", word):
                scan(re.sub(r"\$\(|`", "\n", word).replace(")", "\n"), where)
            if os.path.basename(word) != "git":
                continue
            at, i, config = where, n + 1, {}
            while i < len(words) and words[i].startswith("-"):
                opt = words[i]
                value = words[i + 1] if i + 1 < len(words) else ""
                if opt == "-C":
                    at = None if at is None or "$" in value else os.path.join(at, os.path.expanduser(value))
                elif opt == "-c":
                    key, _, val = value.partition("=")
                    config[key.lower()] = val
                elif opt.startswith(("--git-dir", "--work-tree")):
                    at = None
                i += 2 if opt in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
            if words[i : i + 1] == ["push"]:
                check_push(words[i + 1 :], at, config)


command, cwd = sys.argv[1], sys.argv[2]
try:
    scan(command, cwd)
except Refused as why:
    print(why)
except ValueError:
    if re.search(r"\bgit\b[\s\S]*\bpush\b", command):
        print("could not be read as shell words and mentions a git push")
PY

if ! REASON=$(python3 -c "$PUSH_CHECK" "$COMMAND" "$CWD"); then
  block "git push" "could not be checked for a force push or a push to the default branch"
fi
[[ -z "$REASON" ]] || block "git push" "$REASON"

exit 0
