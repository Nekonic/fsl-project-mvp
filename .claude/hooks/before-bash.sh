#!/bin/sh

command -v jq >/dev/null 2>&1 || exit 0
command="$(jq -r '.tool_input.command // empty' 2>/dev/null)"
[ -n "$command" ] || exit 0

if printf '%s\n' "$command" | grep -qE '(^|[^[:alnum:]_.-])p(grep|kill)([[:space:]]+-[^[:space:]]+)*[[:space:]]+-[[:alpha:]]*f'; then
  jq -cn '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:"pgrep -f and pkill -f match the whole command line of every process, so they also match the shell running this very command and other sessions'\'' processes that mention the pattern. Find the process by its name (pgrep -x <name>), by its pid file or recorded pid, or stop it through what started it (systemctl, docker, TaskStop). Why: on 2026-11-30 such a match killed its own shell (DECISIONS, check 11). Only the -f form is refused; pgrep and pkill by name are fine. The aim is to touch only the process you mean."}}'
fi
exit 0
