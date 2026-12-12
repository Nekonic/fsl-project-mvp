from __future__ import annotations

import re
import shlex
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from domain.round_rules import Matchup
from domain.types import FieldError

STEP, OBJECTIVE = "step", "objective"
REQUEST, COMMAND, LOOT = "request", "command", "loot"
CHECK_KINDS = (REQUEST, COMMAND, LOOT)
STEP_FIELDS = ("key", "name", "check")
KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
PROGRAM = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
SEPARATORS = frozenset({";", "&&", "||", "|", "&", "(", ")"})
PREFIXES = frozenset({"sudo", "time", "nohup", "env", "exec", "command", "timeout", "nice", "stdbuf",
                      "proxychains", "proxychains4", "torsocks", "xargs", "watch"})
SHELLS = frozenset({"bash", "sh", "dash", "zsh"})
COMMAND_STRING_OPTION = re.compile(r"-[A-Za-z]*c[A-Za-z]*")
OPTION_VALUES = {
    "sudo": frozenset({"-C", "-D", "-g", "-p", "-R", "-r", "-t", "-T", "-U", "-u", "--close-from", "--chdir",
                       "--group", "--prompt", "--chroot", "--role", "--type", "--command-timeout", "--other-user",
                       "--user"}),
    "timeout": frozenset({"-k", "-s", "--kill-after", "--signal"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "time": frozenset({"-f", "-o", "--format", "--output"}),
    "exec": frozenset({"-a"}),
    "proxychains": frozenset({"-f"}),
    "proxychains4": frozenset({"-f"}),
    "torsocks": frozenset({"-u", "-p", "-a", "-P"}),
    "xargs": frozenset({"-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter", "--max-lines",
                        "--max-args", "--max-procs", "--max-chars", "--process-slot-var"}),
    "watch": frozenset({"-n", "-q", "--interval", "--equexit"}),
}
SHELL_KEYWORDS = frozenset({"!", "{", "}", "if", "then", "elif", "else", "fi", "while", "until", "do", "done",
                            "esac"})
KEYWORDS_BEFORE_WORDS = frozenset({"for", "select", "case", "function", "[["})
DURATION = re.compile(r"[0-9.]+[smhd]?")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
STEPS_SHOWN_IN = frozenset({Matchup.SANDBOX})


@dataclass(frozen=True)
class Check:
    kind: str
    value: str = ""


@dataclass(frozen=True)
class Step:
    key: str
    name: str
    check: Check


@dataclass(frozen=True)
class Trail:
    paths: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    loot_sent: bool = False


@dataclass(frozen=True)
class ObjectiveMark:
    key: str
    name: str
    fell: bool


@dataclass(frozen=True)
class MissionLine:
    key: str
    name: str
    group: str
    done: bool


@dataclass(frozen=True)
class Missions:
    steps: tuple[Step, ...] = ()
    objectives: tuple[ObjectiveMark, ...] = field(default_factory=tuple)
    own_steps: bool = False


def own_steps(setup_missions: object) -> bool:
    return isinstance(setup_missions, list) and bool(setup_missions)


def shows_steps(matchup: str, own: bool) -> bool:
    return own or (matchup in tuple(Matchup) and Matchup(matchup) in STEPS_SHOWN_IN)


def check_of(text: object) -> Check | None:
    if not isinstance(text, str):
        return None
    kind, _, value = text.strip().partition(" ")
    value = value.strip()
    if kind == LOOT:
        return Check(LOOT) if not value else None
    if kind == REQUEST:
        return Check(REQUEST, value) if value.startswith("/") and not any(part.isspace() for part in value) else None
    if kind == COMMAND:
        return Check(COMMAND, value) if PROGRAM.fullmatch(value) else None
    return None


def step_errors(given: object, at: str, takes_loot: bool) -> list[FieldError]:
    if not isinstance(given, list):
        return [FieldError(at, "not_a_list")]
    errors: list[FieldError] = []
    seen: set[str] = set()
    for index, step in enumerate(given):
        here = f"{at}[{index}]"
        if not isinstance(step, Mapping):
            errors.append(FieldError(here, "not_an_object"))
            continue
        errors += [FieldError(f"{here}.{name}", "unknown_field", (("choices", STEP_FIELDS),))
                   for name in step if name not in STEP_FIELDS]
        key = step.get("key")
        if not isinstance(key, str) or not KEY.fullmatch(key):
            errors.append(FieldError(f"{here}.key", "not_a_key"))
        elif key in seen:
            errors.append(FieldError(f"{here}.key", "duplicate_key"))
        else:
            seen.add(key)
        name = step.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(FieldError(f"{here}.name", "required"))
        check = check_of(step.get("check"))
        if check is None:
            errors.append(FieldError(f"{here}.check", "not_a_check", (("choices", CHECK_KINDS),)))
        elif check.kind == LOOT and not takes_loot:
            errors.append(FieldError(f"{here}.check", "loot_not_taken"))
    return errors


def steps_of(given: object) -> tuple[Step, ...]:
    if not isinstance(given, list):
        return ()
    made = []
    for step in given:
        check = check_of(step.get("check")) if isinstance(step, Mapping) else None
        if check is not None and isinstance(step.get("key"), str) and isinstance(step.get("name"), str):
            made.append(Step(key=step["key"], name=step["name"], check=check))
    return tuple(made)


def words_of(line: str) -> list[str]:
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return line.split()


def command_string(after_shell: list[str]) -> str:
    for at, word in enumerate(after_shell[:-1]):
        if word in SEPARATORS:
            return ""
        if COMMAND_STRING_OPTION.fullmatch(word):
            return after_shell[at + 1]
    return ""


def programs_in(line: str) -> frozenset[str]:
    found: set[str] = set()
    words = words_of(line)
    leading, wrapper, value_next = True, "", False
    for at, word in enumerate(words):
        if word in SEPARATORS:
            leading, wrapper, value_next = True, "", False
            continue
        if not leading:
            continue
        if value_next:
            value_next = False
            continue
        if word in KEYWORDS_BEFORE_WORDS:
            leading = False
            continue
        if word in SHELL_KEYWORDS or ASSIGNMENT.fullmatch(word):
            continue
        if word.startswith("-"):
            value_next = word in OPTION_VALUES.get(wrapper, ())
            continue
        if word in PREFIXES:
            wrapper = word
            continue
        if wrapper and DURATION.fullmatch(word):
            continue
        leading = False
        if wrapper == "watch" and any(part.isspace() for part in word):
            found |= programs_in(word)
            continue
        program = PurePosixPath(word).name
        found.add(program)
        if program in SHELLS:
            found |= programs_in(command_string(words[at + 1:]))
    return frozenset(found)


def requested(path: str, prefix: str) -> bool:
    return path.split("?", 1)[0].startswith(prefix)


def step_done(step: Step, trail: Trail) -> bool:
    check = step.check
    if check.kind == LOOT:
        return trail.loot_sent
    if check.kind == REQUEST:
        return any(requested(path, check.value) for path in trail.paths)
    if check.kind == COMMAND:
        return check.value in trail.tools or any(check.value in programs_in(line) for line in trail.commands)
    return False


def steps_done(steps: Iterable[Step], trail: Trail) -> frozenset[str]:
    return frozenset(step.key for step in steps if step_done(step, trail))


def lines(matchup: str, missions: Missions, done: Iterable[str]) -> tuple[MissionLine, ...]:
    finished = frozenset(done)
    shown = missions.steps if shows_steps(matchup, missions.own_steps) else ()
    return tuple(MissionLine(key=step.key, name=step.name, group=STEP, done=step.key in finished) for step in shown) \
        + tuple(MissionLine(key=mark.key, name=mark.name, group=OBJECTIVE, done=mark.fell) for mark in missions.objectives)
