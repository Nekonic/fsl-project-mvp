from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from pathlib import PurePosixPath

from domain import missions

SEPARATORS = frozenset("|;&\n")
DOUBLED_SEPARATORS = frozenset({"||", "&&", ";;"})
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
WRAPPERS = frozenset({"sudo", "env", "time", "nohup", "timeout", "nice", "stdbuf", "proxychains", "proxychains4",
                      "torsocks", "exec", "xargs", "watch", "bash", "sh", "dash", "zsh"})
SHELLS = frozenset({"bash", "sh", "dash", "zsh"})
SHELL_KEYWORDS = missions.SHELL_KEYWORDS | {"("}
OPENING_QUOTES = "'\"({`$"
ESCAPED_QUOTE = "'\"'\"'"
SINGLE_QUOTED_WITH_QUOTES = re.compile("'([^']*(?:" + re.escape(ESCAPED_QUOTE) + "[^']*)+)'")
EXPANDS_IN_DOUBLE_QUOTES = frozenset('"$`\\!')


def names_a_target(part: str, names: Sequence[str]) -> bool:
    return any(re.search(r"(?:://|^|[\s'\"@])" + re.escape(name) + r"(?![\w.-])", part) for name in names)


def shell_commands(text: str) -> list[tuple[int, int]]:
    spans, start, depth, quote, at = [], 0, 0, "", 0
    while at < len(text):
        char = text[at]
        if quote == "'":
            quote = "" if char == "'" else quote
        elif char == "\\":
            at += 1
        elif quote == '"':
            quote = "" if char == '"' else quote
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and char in SEPARATORS and not redirects(text, at):
            spans.append((start, at))
            at += 2 if text[at:at + 2] in DOUBLED_SEPARATORS else 1
            start = at
            continue
        at += 1
    spans.append((start, len(text)))
    return [(begin + len(text[begin:end]) - len(text[begin:end].lstrip()), begin + len(text[begin:end].rstrip()))
            for begin, end in spans if text[begin:end].strip()]


def redirects(text: str, at: int) -> bool:
    return text[at] == "&" and ((at > 0 and text[at - 1] in "<>") or text[at + 1:at + 2] == ">")


def command_words(command: str) -> list[str]:
    try:
        words = shlex.split(command)
    except ValueError:
        words = [word.lstrip(OPENING_QUOTES) for word in command.split()]
    return [word for word in words if word and not ASSIGNMENT.match(word)]


def program_words(command: str) -> list[str]:
    words = command_words(command)
    wrapper = ""
    while words and (PurePosixPath(words[0]).name in WRAPPERS or words[0] in SHELL_KEYWORDS
                     or words[0].startswith("-") or words[0].isdigit() or words[0] in missions.KEYWORDS_BEFORE_WORDS):
        if words[0] in missions.KEYWORDS_BEFORE_WORDS:
            return []
        if PurePosixPath(words[0]).name in SHELLS and "-c" in words[1:-1]:
            return ["-c", words[words.index("-c", 1) + 1]]
        if words[0] in missions.OPTION_VALUES.get(wrapper, ()):
            words = words[2:]
            continue
        wrapper = PurePosixPath(words[0]).name if PurePosixPath(words[0]).name in WRAPPERS else wrapper
        words = words[1:]
    return words


def tool_of(text: str, names: Sequence[str]) -> str | None:
    for start, end in shell_commands(text):
        part = text[start:end]
        if not names_a_target(part, names):
            continue
        words = program_words(part)
        if words[:1] == ["-c"]:
            inner = tool_of(words[1], names)
            if inner:
                return inner
            continue
        inside = substitutions(part)
        if inside and not names_a_target(outside_of(part, inside), names):
            inner = next((tool for start, end in inside if (tool := tool_of(part[start:end], names))), None)
            if inner:
                return inner
        return PurePosixPath(words[0]).name if words else None
    return None


def substitutions(text: str) -> list[tuple[int, int]]:
    spans, opened, quote, at = [], [], "", 0
    while at < len(text):
        char = text[at]
        if quote == "'":
            quote = "" if char == "'" else quote
        elif char == "\\":
            at += 1
        elif char == "'" and not quote and not opened:
            quote = char
        elif text[at:at + 2] == "$(":
            opened.append(at + 2)
            at += 1
        elif char == "(" and opened:
            opened.append(-1)
        elif char == ")" and opened:
            start = opened.pop()
            if start >= 0 and not opened:
                spans.append((start, at))
        elif char == "`" and not opened:
            close = text.find("`", at + 1)
            if close < 0:
                break
            spans.append((at + 1, close))
            at = close
        at += 1
    return spans


def outside_of(text: str, spans: Sequence[tuple[int, int]]) -> str:
    kept, last = [], 0
    for start, end in spans:
        kept.append(text[last:start])
        last = end
    return "".join(kept) + text[last:]


def program_of(text: str) -> str | None:
    for start, end in shell_commands(text):
        words = program_words(text[start:end])
        if words[:1] == ["-c"]:
            return program_of(words[1])
        if words:
            return PurePosixPath(words[0]).name
    return None


def double_quoted(found: re.Match) -> str:
    argument = found[1].replace(ESCAPED_QUOTE, "'")
    return found[0] if EXPANDS_IN_DOUBLE_QUOTES & set(argument) else f'"{argument}"'


def as_typed(command: str) -> str:
    return SINGLE_QUOTED_WITH_QUOTES.sub(double_quoted, command)
