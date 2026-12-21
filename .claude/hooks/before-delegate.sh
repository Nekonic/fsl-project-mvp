#!/bin/sh

work="${CR_WORK_DIR:-$HOME/.cache/fsl-work}"
facts="$work/facts.txt"
masked_list="${CR_MASKED_NAMES:-$work/masked-names.txt}"
oldest_minutes=30
payload="$(cat)"

deny() {
  jq -cn --arg reason "$1" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$reason}}'
  exit 0
}

if ! command -v jq >/dev/null 2>&1; then
  exit 0
fi

brief="$(printf '%s' "$payload" | jq -r '[.tool_input.prompt, .tool_input.script, .tool_input.description] | map(select(. != null) | tostring) | join("\n")' 2>/dev/null)"
masked_names="$(sed 's/^[[:space:]]*//; s/[[:space:]]*$//' "$masked_list" 2>/dev/null | grep -v '^$')"
if [ -n "$masked_names" ] && printf '%s' "$payload" | jq -r '.tool_input | tostring' 2>/dev/null | grep -qiF -e "$masked_names"; then
  deny "The brief holds a name listed in $masked_list. Write 컨트롤러 instead, and do not open or copy that list. The user, 12-21: \"개인정보니까 학습에도 쳐 쓰지 말고\", \"앞으로 그거 본명 말고 컨트롤러라 하고 마스킹 해라\"."
fi
if [ ! -f "$facts" ]; then
  deny "No $facts. Run bin/facts first and name facts.txt in the brief, quoting the lines the delegated work depends on. Why: briefs written from memory sent agents to act on stale facts."
fi
if [ -n "$(find "$facts" -mmin +"$oldest_minutes" 2>/dev/null)" ]; then
  deny "$facts is older than $oldest_minutes minutes. Run bin/facts again and write the brief from what it prints. Why: what the cloud and dev hold changes within minutes."
fi
case "$brief" in
  *facts.txt*) ;;
  *) deny "The brief does not name facts.txt. Every fact a brief gives (what dev holds, what the VM runs, slot states, settings) comes from $facts, written by bin/facts in the last $oldest_minutes minutes; name the file and quote the lines used." ;;
esac
