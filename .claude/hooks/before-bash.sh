#!/bin/sh

command -v jq >/dev/null 2>&1 || exit 0
command -v python3 >/dev/null 2>&1 || exit 0
command="$(jq -r '.tool_input.command // empty' 2>/dev/null)"
[ -n "$command" ] || exit 0

matched="$(CR_COMMAND="$command" python3 - <<'EOF'
import os
import re

QUOTED = re.compile(r"'([^']*)'|\"((?:[^\"\\]|\\.)*)\"")
SEPARATOR = re.compile(r"\$\(|[;&|(`\n{}]")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "su"}
SHELL_COMMAND_FLAG = re.compile(r"^-[A-Za-z]*c$")
WRAPPERS = {"sudo", "timeout", "nice", "exec", "command", "env", "xargs", "nohup", "time", "stdbuf", "ionice"}
OPTIONS_WITH_VALUE = {
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-R", "-T"},
    "timeout": {"-s", "-k"},
    "nice": {"-n"},
    "env": {"-u", "-C", "-S"},
    "ionice": {"-c", "-n", "-p"},
    "stdbuf": {"-i", "-o", "-e"},
    "xargs": {"-I", "-n", "-P", "-L", "-d", "-a", "-E", "-s"},
}
WRAPPER_ARGUMENT = re.compile(r"^(-\S*|\d\S*)$")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
WHOLE_LINE = re.compile(r"^(-[A-Za-z]*f[A-Za-z]*|--full)$")
MATCHERS = ("pgrep", "pkill")


def program(token):
    return token.rsplit("/", 1)[-1]


def command_start(tokens):
    index = 0
    wrapper = None
    while index < len(tokens):
        token = tokens[index]
        if program(token) in WRAPPERS:
            wrapper = program(token)
        elif ASSIGNMENT.match(token):
            pass
        elif wrapper and token in OPTIONS_WITH_VALUE.get(wrapper, ()):
            index += 1
        elif not (index and WRAPPER_ARGUMENT.match(token)):
            break
        index += 1
    return index


def segment_matches(segment):
    tokens = segment.split()
    if any(program(token) == "ssh" for token in tokens[:1]):
        starts = [index for index, token in enumerate(tokens) if program(token) in MATCHERS]
    else:
        index = command_start(tokens)
        starts = [index] if index < len(tokens) and program(tokens[index]) in MATCHERS else []
    return any(WHOLE_LINE.match(token) for start in starts for token in tokens[start + 1:])


def runs_its_quoted_argument(before):
    tokens = SEPARATOR.split(before)[-1].split()
    programs = [program(token) for token in tokens]
    start = command_start(tokens)
    if "ssh" in programs or (start < len(tokens) and programs[start] in ("eval", "watch")):
        return True
    return bool(tokens) and bool(SHELLS & set(programs)) and bool(SHELL_COMMAND_FLAG.match(tokens[-1]))


def matches(text):
    outside = ""
    position = 0
    for quoted in QUOTED.finditer(text):
        outside += text[position:quoted.start()]
        content = quoted.group(1) if quoted.group(1) is not None else quoted.group(2)
        if runs_its_quoted_argument(outside) and matches(content):
            return True
        outside += " Q "
        position = quoted.end()
    outside += text[position:]
    return any(segment_matches(segment) for segment in SEPARATOR.split(outside))


print("yes" if matches(os.environ["CR_COMMAND"]) else "")
EOF
)"
if [ "$matched" = yes ]; then
  jq -cn '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"deny",permissionDecisionReason:"pgrep -f and pkill -f (or --full) match the whole command line of every process, so they also match the shell running this very command and other sessions'\'' processes that mention the pattern. Find the process by its name (pgrep -x <name>), by its pid file or recorded pid, or stop it through what started it (systemctl, docker, TaskStop). Why: on 2026-11-30 such a match killed its own shell (DECISIONS, check 11). Only pgrep or pkill run as a command with -f or --full is refused; the same words inside a search pattern or a message, and pgrep or pkill by name, are fine. The aim is to touch only the process you mean."}}'
fi
exit 0
