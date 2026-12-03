#!/bin/sh
cat <<'JSON'
{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"The user's message decides. (1) If it asks a question, answer it in text first, short, before any tool call; if the answer is that work is not running, start it again in the same turn. (2) An interrupt (Esc) or a rejected tool call refuses that one action only: do not run that exact call again, fix what the user's words point at, and keep every other piece of work going. Background agents killed by the interrupt are restarted in the same turn unless the user said in words to stop them. Stop all work only when the user says so in words. (3) Do what the message asks and the open work it belongs to; no unrelated extra steps."}}
JSON
