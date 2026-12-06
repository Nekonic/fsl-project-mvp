#!/bin/sh

work="${CR_WORK_DIR:-$HOME/.cache/fsl-work}"
facts="$work/facts.txt"
asked="$work/asked-words.txt"
oldest_minutes=30
payload="$(cat)"

deny() {
  jq -cn --arg reason "$1" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:$reason}}'
  exit 0
}

checklist="Before this delegation, check the brief against the mistakes the user has caught (DECISIONS 2026-11-28 and 2026-11-30; memory review-first-verify-last). They aim at an agent that does the asked work on current facts without hour-long runs; they do not forbid a live step the change needs. (1) Live scope: every live step names the changed file that needs it; acceptance only the modules \`bin/verify --changed --live\` lists; one live round per behaviour the change adds; nothing a unit test already proves; no second round to see a parameter. (1b) While fixing, run only bin/verify --changed; full acceptance runs once, after a review round finds nothing; any step over an hour is an error to stop and diagnose, so the final check of a fix runs only --changed --live modules; the release final check is the release skill step 4 (acceptance in groups, each under an hour). (2) Every fact in the brief (what a doc says, what a branch holds, what the cloud runs) was read this session from origin, not recalled. (3) No SendMessage to a workflow agent; to change a running workflow, stop it only when no replace or bake is mid-way. (4) The user's own words decide; no CVP or account tier (the user objected on 2026-11-25 when a refusal was blamed on the account; memory attack-prompt-is-my-job). (5) Do not ask for a list of what the agent could not verify; ask for the command run and one output line per fact, and name the read-only means it may use (the OpenStack CLI under ~/.cache/fsl-work/osc, curl, read-only ssh, git, grep). Why: on 2026-12-05 all five items agents returned as unverified were checkable, and the open-checks hook now sends back a report whose unchecked items carry no command (DECISIONS 2026-12-05, check 14). If the brief breaks one, rewrite it before sending."

if ! command -v jq >/dev/null 2>&1; then
  exit 0
fi

forbids_chown() {
  if printf '%s\n' "$1" | grep -qE '/opt/cr|ssh[^[:cntrl:]]*192\.168\.2\.247|ubuntu@192\.168\.2\.247' \
    && ! printf '%s\n' "$1" | grep -iF chown | grep -F /opt/cr | grep -qiE 'never|do not|don.t|no chown|금지|하지 말|말 것'; then
    deny "The $2 reaches the platform VM (ssh to 192.168.2.247 or /opt/cr) without a line forbidding chown under /opt/cr. Add one line, for example: Never chown anything under /opt/cr; its secret files belong to uid 10001 (deploy/openstack/platform.yaml) and the platform cannot read them otherwise. Why: on 2026-11-30 a chown there took the platform secrets from uid 10001 (DECISIONS, check 10). Only chown is meant; reading, editing and docker commands there are not refused."
  fi
}

if [ "$(printf '%s' "$payload" | jq -r '.tool_name // empty' 2>/dev/null)" = SendMessage ]; then
  forbids_chown "$(printf '%s' "$payload" | jq -r '.tool_input.message // empty | if type == "string" then . else tojson end' 2>/dev/null)" "message"
  exit 0
fi

brief="$(printf '%s' "$payload" | jq -r '[.tool_input.prompt, .tool_input.script, .tool_input.description] | map(select(. != null) | tostring) | join("\n")' 2>/dev/null)"
if [ ! -f "$facts" ]; then
  deny "No $facts. Run bin/facts first, read what it printed, and name facts.txt in the brief (quote the lines the delegated work depends on). Why: briefs written from memory sent agents to act on stale facts (DECISIONS 2026-11-28, check 3)."
fi
if [ -n "$(find "$facts" -mmin +"$oldest_minutes" 2>/dev/null)" ]; then
  deny "$facts is older than $oldest_minutes minutes. Run bin/facts again, then write the brief from what it prints, naming facts.txt. Why: what the cloud and dev hold changes within minutes."
fi
case "$brief" in
  *facts.txt*) ;;
  *) deny "The brief does not name facts.txt. Every fact a brief gives (what dev holds, what the VM runs, slot states, settings) comes from $facts, written by bin/facts in the last $oldest_minutes minutes; name the file and quote the lines used. A brief that uses no fact from it only has to name it." ;;
esac

forbids_chown "$brief" "brief"

words="$(grep -v '^[[:space:]]*$' "$asked" 2>/dev/null | paste -sd, - | sed 's/,/, /g')"
note=""
if [ -n "$words" ]; then
  note="The user asked what these words mean ($asked): $words. In anything the user will read, explain each one where it is used, or write what it means instead. Why: the user did not understand them (DECISIONS 2026-11-28, check 5); writing the meaning in plain words is better than a gloss, and code or file names are not meant. On product screens write the meaning, never a gloss (korean-ui-wording)."
fi

prompt="$(printf '%s' "$payload" | jq -r '.tool_input.prompt // empty' 2>/dev/null)"
if [ -n "$note" ] && [ -n "$prompt" ]; then
  printf '%s' "$payload" | jq -c --arg note "$note" --arg checklist "$checklist" \
    '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"allow",updatedInput:(.tool_input | .prompt = (.prompt + "\n\n" + $note)),additionalContext:$checklist}}'
  exit 0
fi
jq -cn --arg context "$checklist${note:+ $note}" '{hookSpecificOutput:{hookEventName:"PreToolUse",additionalContext:$context}}'
