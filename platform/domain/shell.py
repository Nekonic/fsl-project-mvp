from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from pathlib import PurePosixPath

from domain import missions

SEPARATORS = frozenset("|;&\n")
DOUBLED_SEPARATORS = frozenset({"||", "&&", ";;"})
QUOTED, GROUPED = -1, -2
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
WRAPPERS = frozenset({"sudo", "env", "time", "nohup", "timeout", "nice", "stdbuf", "proxychains", "proxychains4",
                      "torsocks", "exec", "xargs", "watch", "bash", "sh", "dash", "zsh"})
SHELLS = frozenset({"bash", "sh", "dash", "zsh"})
SHELL_KEYWORDS = missions.SHELL_KEYWORDS | {"("}
OPENING_QUOTES = "'\"({`$"
ESCAPED_QUOTE = "'\"'\"'"
SINGLE_QUOTED_WITH_QUOTES = re.compile("'([^']*(?:" + re.escape(ESCAPED_QUOTE) + "[^']*)+)'")
DEEPEST_NESTING = 50
EXPANDS_IN_DOUBLE_QUOTES = frozenset('"$`\\!')


def names_a_target(part: str, names: Sequence[str]) -> bool:
    return any(re.search(r"(?:://|^|[\s'\"@])" + re.escape(name) + r"(?![\w.-])", part) for name in names)


def scanned(text: str) -> tuple[list[int], list[tuple[int, int]]]:
    breaks, spans, opened, inside, at = [], [], [], 0, 0
    while at < len(text):
        char, quoted = text[at], opened[-1:] == [QUOTED]
        if char == "\\":
            at += 1
        elif char == '"':
            opened.pop() if quoted else opened.append(QUOTED)
        elif text.startswith("$(", at):
            opened.append(at + 2)
            inside += 1
            at += 1
        elif char == "`" and not inside and (close := text.find("`", at + 1)) > 0:
            spans.append((at + 1, close))
            at = close
        elif quoted:
            pass
        elif char == "'":
            close = text.find("'", at + 1)
            at = close if close > 0 else len(text)
        elif char == "(":
            opened.append(GROUPED)
        elif char == ")" and opened:
            start = opened.pop()
            if start != GROUPED:
                inside -= 1
                if not inside:
                    spans.append((start, at))
        elif not opened and char in SEPARATORS and not redirects(text, at):
            breaks.append(at)
            at += text[at:at + 2] in DOUBLED_SEPARATORS
        at += 1
    return breaks, spans


def shell_commands(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for at in scanned(text)[0]:
        spans.append((start, at))
        start = at + (2 if text[at:at + 2] in DOUBLED_SEPARATORS else 1)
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


def tool_of(text: str, names: Sequence[str], depth: int = DEEPEST_NESTING) -> str | None:
    if not depth:
        return None
    for start, end in shell_commands(text):
        part = text[start:end]
        if not names_a_target(part, names):
            continue
        words = program_words(part)
        if words[:1] == ["-c"]:
            inner = tool_of(words[1], names, depth - 1)
            if inner:
                return inner
            continue
        inside = scanned(part)[1]
        if inside and not names_a_target(outside_of(part, inside), names):
            inner = next((tool for start, end in inside if (tool := tool_of(part[start:end], names, depth - 1))), None)
            if inner:
                return inner
        return PurePosixPath(words[0]).name if words else None
    return None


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
