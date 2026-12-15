from __future__ import annotations

import codecs
import re
import shlex
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

from cr.config import BoxConfig
from cr.errors import NotFound
from sandbox import notices
from sandbox.runner import RangeUnavailable

ATTACKER_ROLE = "attacker"
RUNS = "/var/lib/cr-runs"
OUTPUT_LIMIT = 65536
ANSWER_LIMIT = 2 * 1024 * 1024
ANSWER_HEAD = b"cr.run="
COMMANDS_KEY = "commands"
HEARTBEAT_KEY = "heartbeat"
MARK_KEY = "mark"
FORKS_KEY = "forks"
GROUPS_KEY = "groups"
TYPED, IDLE = "typed", "idle"
SHELLS = frozenset({"bash", "-bash", "sh", "-sh", "dash", "zsh", "-zsh", "ksh", "mksh", "fish", "tcsh", "csh",
                    "rbash", "yash", "busybox"})
SHELL_START = frozenset({"bash", "env"})
LOGIN_START = frozenset({
    ("id", "-u"), ("locale",), ("tr", ":", "\\n"), ("grep", "-q", "^/sbin$"), ("/bin/sh", "/usr/bin/kali-motd"),
    ("tput", "setaf", "1"), ("dircolors", "-b"),
    ("run-parts", "--list", "--regex", "^[a-zA-Z0-9_][a-zA-Z0-9._-]*\\.sh$", "/etc/profile.d"),
})
LOGIN_START_PROGRAMS = frozenset(PurePosixPath(start[0]).name for start in LOGIN_START)
HELPERS = frozenset({"/usr/sbin/unix_chkpwd"})
SHELL_HANDLERS = frozenset({"command-not-found"})
SYSTEM_DIRS = ("/usr/", "/bin/", "/sbin/", "/lib/", "/etc/")
USER_MANAGER = ("/usr/lib/systemd/systemd", "--user")
LINEAGE_DEPTH = 64
COMM_LENGTH = 15
HEARTBEAT_PROGRAM = "/usr/local/libexec/command-heartbeat"
HEARTBEAT_EVERY = timedelta(seconds=30)
STOPPED_AFTER = 3 * HEARTBEAT_EVERY
SYSCALL, EXECVE = "SYSCALL", "EXECVE"
ENRICHMENT = re.compile(r"\x1d|#035(?=[A-Z_]+=)")
AUDIT_RECORD = re.compile(r"type=(\w+) msg=audit\((\d+\.\d+):(\d+)\):\s*(.*)")
AUDIT_FIELD = re.compile(r'([\w\[\]]+)=("[^"]*"|\S+)')


class AttackerUnavailable(RangeUnavailable):
    code = "attacker_unavailable"


class UnknownOrigin(NotFound):
    code = "unknown_origin"


@dataclass(frozen=True)
class Command:
    at: datetime
    session: str
    text: str
    boot: int = 0
    typed: str = ""
    line: str = ""
    whole: str = ""


@dataclass(frozen=True)
class Exec:
    at: datetime
    serial: str
    key: str
    pid: str
    parent: str
    session: str
    exe: str
    comm: str
    ran: bool
    argv: tuple[str, ...]
    child: str = ""
    boot: int = 0
    called_with: tuple[str, ...] = ()
    arguments_lost: bool = False

    @property
    def scope(self) -> str:
        return f"{self.boot}/{self.session}"


@dataclass(frozen=True)
class Stop:
    since: datetime
    until: datetime | None


@dataclass(frozen=True)
class Unmarked:
    session: str
    since: datetime
    boot: int = 0


@dataclass(frozen=True)
class Shipped:
    commands: tuple[Command, ...]
    heartbeats: tuple[datetime, ...]
    unmarked: tuple[Unmarked, ...] = ()


@dataclass(frozen=True)
class RunOutput:
    output: str
    offset: int
    done: bool
    exit_code: int | None


@dataclass(frozen=True)
class RunAnswer:
    output: bytes
    ended_at: datetime | None


def origins(described, config: BoxConfig) -> list[dict]:
    box = config.proxy
    terminal = config.attacker

    standing = [
        (segment, {node.name: node.address for node in segment.nodes})
        for segment in described.segments
        if any(node.name == box for node in segment.nodes)
    ]
    if not standing:
        raise AttackerUnavailable(f"{box} is on no network at all")

    found = [
        {
            "id": segment.id,
            "network": segment.network,
            "label": segment.origin,
            "subnet": segment.subnet,
            "source_ip": addresses[box],
            "direct_ip": addresses.get(terminal, ""),
            "address": addresses.get(config.way_in) or segment.gateway,
            "default": segment.id == config.default_origin,
        }
        for segment, addresses in standing
        if segment.origin and addresses.get(box)
    ]
    return sorted(found, key=lambda origin: origin["id"])


def find(described, origin_id: str | None, config: BoxConfig) -> dict:
    available = origins(described, config)
    if not origin_id:
        if not available:
            raise UnknownOrigin("the stack offers no origin to attack from")
        return next((o for o in available if o["default"]), available[0])
    for origin in available:
        if origin["id"] == origin_id:
            return origin
    raise UnknownOrigin(
        f"no origin {origin_id!r}; the stack offers "
        f"{[o['id'] for o in available]}"
    )


def kali_address(adapter) -> str:
    return adapter.address(ATTACKER_ROLE)


def launch_with(launcher, config: BoxConfig):
    def launch(argv: list[str], timeout: float = 600.0):
        return launcher(config.tool_image, argv, timeout=timeout)

    return launch


def shipped(records: Iterable[str]) -> Shipped:
    calls: dict[str, dict[str, str]] = {}
    arguments: dict[str, dict[str, str]] = {}
    stamps: dict[str, datetime] = {}
    for record in records:
        found = AUDIT_RECORD.search(ENRICHMENT.split(record, 1)[0])
        if found is None:
            continue
        kind, seconds, serial, rest = found.groups()
        if kind not in (SYSCALL, EXECVE):
            continue
        event = f"{seconds}:{serial}"
        stamps[event] = datetime.fromtimestamp(float(seconds), timezone.utc)
        (calls if kind == SYSCALL else arguments)[event] = dict(AUDIT_FIELD.findall(rest))
    ran = _by_boot(sorted((_exec(stamps[event], event.split(":", 1)[1], call, arguments.get(event) or {})
                           for event, call in calls.items()), key=lambda one: (one.at, int(one.serial))))
    lineage = _Lineage(ran)
    return Shipped(commands=tuple(lineage.commands()),
                   heartbeats=tuple(one.at for one in ran if one.key == HEARTBEAT_KEY),
                   unmarked=tuple(lineage.unmarked()))


def _by_boot(ran: list[Exec]) -> list[Exec]:
    boot, highest, found = 0, 0, []
    for one in ran:
        serial = int(one.serial)
        if serial < highest // 2:
            boot, highest = boot + 1, 0
        highest = max(highest, serial)
        found.append(replace(one, boot=boot))
    return found


def stops(heartbeats: Iterable[datetime], start: datetime, until: datetime, closed: bool) -> list[Stop]:
    found, last = [], start
    for beat in sorted(beat for beat in heartbeats if start <= beat <= until):
        if beat - last > STOPPED_AFTER:
            found.append(Stop(since=last, until=beat))
        last = max(last, beat)
    if closed and until - last > STOPPED_AFTER:
        found.append(Stop(since=last, until=None))
    return found


def within(typed: Iterable[Command], start: datetime, end: datetime | None) -> list[Command]:
    return [command for command in typed if command.at >= start and (end is None or command.at <= end)]


def unmarked_within(shipped: Shipped, start: datetime, end: datetime | None) -> list[Unmarked]:
    found = []
    for told in shipped.unmarked:
        if end is not None and told.since > end:
            continue
        if told.since >= start:
            found.append(told)
        elif any((command.boot, command.session) == (told.boot, told.session)
                 for command in within(shipped.commands, start, end)):
            found.append(Unmarked(session=told.session, since=start, boot=told.boot))
    return found


def _exec(at: datetime, serial: str, call: dict[str, str], arguments: dict[str, str]) -> Exec:
    count = int(arguments.get("argc", "0")) if arguments.get("argc", "0").isdigit() else 0
    argv = tuple(_argument(arguments, index) for index in range(count))
    lost = any(f"a{index}" not in arguments and f"a{index}[0]" not in arguments for index in range(count))
    return Exec(at=at, serial=serial, key=_unquoted(call.get("key", "")), pid=call.get("pid", ""),
                parent=call.get("ppid", ""), session=call.get("ses", ""), exe=_unquoted(call.get("exe", "")),
                comm=_unquoted(call.get("comm", "")), ran=call.get("success") == "yes", argv=argv,
                child=call.get("exit", ""), called_with=(call.get("a0", ""), call.get("a1", "")), arguments_lost=lost)


class _Lineage:
    def __init__(self, ran: list[Exec]):
        self.ran = ran
        self.forks: dict[tuple[str, str], list[int]] = {}
        self.execs: dict[tuple[str, str], list[int]] = {}
        self.marks: dict[tuple[str, str], list[int]] = {}
        self.managed: set[str] = set()
        self.groups: dict[tuple[str, str], list[tuple[int, str]]] = {}
        for order, one in enumerate(ran):
            if one.key == GROUPS_KEY:
                self._grouped(order, one)
            if not one.ran:
                continue
            if one.key == FORKS_KEY and one.child.isdigit():
                self.forks.setdefault((one.scope, one.child), []).append(order)
            elif one.key == COMMANDS_KEY and one.pid.isdigit():
                self.execs.setdefault((one.scope, one.pid), []).append(order)
                if one.exe == USER_MANAGER[0] and USER_MANAGER[1] in one.argv:
                    self.managed.add(one.scope)
            elif one.key == MARK_KEY and (marked := _mark(one)) is not None:
                self.marks.setdefault((one.scope, marked[1]), []).append(order)

    def commands(self) -> list[Command]:
        found = []
        for (scope, pid), orders in self.execs.items():
            if scope in self.managed:
                continue
            for index, order in enumerate(orders):
                one = self.ran[order]
                if self._counts((scope, pid), order, orders[index - 1] if index else None):
                    found.append(order)
        lines: dict[tuple[tuple[str, str], int], list[tuple[int, tuple[str, str], int]]] = {}
        typed: dict[tuple[tuple[str, str], int], str] = {}
        still_typing: set[tuple[tuple[str, str], int]] = set()
        nested: dict[tuple[tuple[str, str], int], list[int]] = {}
        rows = []
        for order in found:
            line = self._typed_line(order)
            if line is None:
                rows.append(([(order, ("", ""), order)], None, None, ""))
                continue
            if line[5]:
                nested.setdefault(line[:2], []).append(order)
                continue
            lines.setdefault(line[:2], []).append((line[2], line[3], order))
            if line[4]:
                still_typing.add(line[:2])
        for key, members in lines.items():
            members.sort()
            text = _mark(self.ran[key[1]])[2]
            parts = self._first_pipeline(members) if key in still_typing else [members]
            whole = key not in still_typing or (len(parts) == 1 and not _lists_commands(text))
            if text and whole:
                typed[key] = text
            joined = self._row(members).text
            rows.extend((part, typed.get(key) if part is parts[0] else None, key, joined) for part in parts)
            rows.extend(([(order, ("", ""), order)], None, key, joined) for order in nested.pop(key, ()))
        rows.extend(([(order, ("", ""), order)], None, None, "") for orders in nested.values() for order in orders)
        return [self._row(members, text, self._typed_as(key), joined)
                for members, text, key, joined in sorted(rows, key=lambda row: min(m[2] for m in row[0]))]

    def _typed_as(self, key: tuple[tuple[str, str], int] | None) -> tuple[str, str]:
        if key is None:
            return "", ""
        mark = self.ran[key[1]]
        return _mark(mark)[2], f"{mark.boot}:{mark.serial}"

    def _first_pipeline(self, members: list[tuple[int, tuple[str, str], int]]
                        ) -> list[list[tuple[int, tuple[str, str], int]]]:
        joined = 1
        while joined < len(members) and self._piped(members[joined - 1], members[joined]):
            joined += 1
        return [members[:joined], *([member] for member in members[joined:])]

    def _piped(self, earlier: tuple[int, tuple[str, str], int], later: tuple[int, tuple[str, str], int]) -> bool:
        jobs = (self._job(earlier[0]), self._job(later[0]))
        if None in jobs:
            return later[0] < earlier[2] and later[1] == earlier[1]
        return jobs[0] == jobs[1]

    def _typed_line(self, order: int) -> tuple[tuple[str, str], int, int, tuple[str, str], bool, bool] | None:
        one = self.ran[order]
        process = (one.scope, one.pid)
        execs = self.execs[process]
        if execs[0] != order:
            replaced = self.ran[execs[bisect_left(execs, order) - 1]]
            found = self._typed_line(execs[0]) if _runs_a_command_string(replaced) else None
            return None if found is None else (*found[:5], True)
        link = self._parent(process, order)
        if link is None:
            return None
        node, forked = link
        forked_by = node
        at = forked
        inside = False
        for _ in range(LINEAGE_DEPTH):
            if node in self.marks:
                marks = self.marks[node]
                before = bisect_right(marks, at)
                if not before or _mark(self.ran[marks[before - 1]])[0] != TYPED:
                    return None
                return node, marks[before - 1], forked, forked_by, before == len(marks), inside
            started = bisect_right(self.execs.get(node, []), at)
            if started:
                if not _runs_a_command_string(self.ran[self.execs[node][started - 1]]):
                    return None
                inside = True
            link = self._parent(node, at)
            if link is None:
                return None
            node, at = link
        return None

    def _grouped(self, order: int, one: Exec) -> None:
        target, group = (_hex_number(value) for value in one.called_with)
        if target is None or group is None or not one.pid.isdigit():
            return
        target = target or int(one.pid)
        self.groups.setdefault((one.scope, str(target)), []).append((order, str(group or target)))

    def _job(self, forked: int) -> str | None:
        one = self.ran[forked]
        return next((group for order, group in self.groups.get((one.scope, one.child), ()) if order > forked), None)

    def _row(self, members: list[tuple[int, tuple[str, str], int]], typed: str | None = None,
             typed_as: tuple[str, str] = ("", ""), whole: str = "") -> Command:
        first = self.ran[min(member[2] for member in members)]
        text = _shown(self.ran[members[0][2]])
        for earlier, later in zip(members, members[1:]):
            text += (" | " if self._piped(earlier, later) else "; ") + _shown(self.ran[later[2]])
        return Command(at=first.at, session=first.session, boot=first.boot, text=typed or text,
                       typed=typed_as[0], line=typed_as[1], whole=whole if typed_as[1] else "")

    def unmarked(self) -> list[Unmarked]:
        marked_scopes = {scope for scope, _ in self.marks}
        found: dict[tuple[str, datetime], Unmarked] = {}
        for command in self.commands():
            scope = f"{command.boot}/{command.session}"
            if scope not in marked_scopes:
                found.setdefault((scope, command.at), Unmarked(command.session, command.at, command.boot))
                marked_scopes.add(scope)
        for (scope, pid), orders in self.execs.items():
            if scope in self.managed:
                continue
            for order in orders:
                one = self.ran[order]
                later = self.marks.get((scope, pid), [])
                if _interactive_shell(one) and bisect_right(later, order) == len(later) \
                        and not self._starting_up((scope, pid), order, one):
                    found.setdefault((scope, one.at), Unmarked(one.session, one.at, one.boot))
        return sorted(found.values(), key=lambda told: (told.since, told.boot, told.session))

    def _counts(self, process: tuple[str, str], order: int, before: int | None) -> bool:
        one = self.ran[order]
        if one.exe in HELPERS or _shell_handler(one) or self._starting_up(process, order, one):
            return False
        if before is not None:
            return _shell_of_its_own(self.ran[before])
        link = self._parent(process, order)
        if link is None:
            return True
        program = self._program_of(*link)
        if program is None:
            return True
        if _runs_a_system_script(program) or _repeats(_as_started(one), _as_started(program)):
            return False
        return not self._spawned_by_a_program(link)

    def _spawned_by_a_program(self, link: tuple[tuple[str, str], int]) -> bool:
        node, at = link
        for _ in range(LINEAGE_DEPTH):
            if node in self.marks:
                return False
            execs = self.execs.get(node, [])
            before = bisect_right(execs, at)
            if before:
                program = self.ran[execs[before - 1]]
                if not _shell_name(program) or _runs_a_system_script(program):
                    return True
                if _interactive_shell(program):
                    return False
            parent = self._parent(node, at)
            if parent is None:
                return False
            node, at = parent
        return False

    def _starting_up(self, process: tuple[str, str], order: int, one: Exec) -> bool:
        if process in self.marks:
            return self._before_first_mark(process, order) and _named(one.exe) in SHELL_START
        node, at = process, order
        for _ in range(LINEAGE_DEPTH):
            link = self._parent(node, at)
            if link is None:
                return False
            node, at = link
            if node in self.marks:
                return self._before_first_mark(node, at) and _login_start(one)
        return False

    def _before_first_mark(self, shell: tuple[str, str], order: int) -> bool:
        marks = self.marks[shell]
        after = bisect_right(marks, order)
        if after == len(marks):
            return False
        since = marks[after - 1] if after else -1
        return any(since < started <= order for started in self.execs.get(shell, ()))

    def _parent(self, process: tuple[str, str], order: int) -> tuple[tuple[str, str], int] | None:
        forks = self.forks.get(process)
        if forks:
            at = forks[bisect_right(forks, order) - 1] if bisect_right(forks, order) else forks[0]
            return (process[0], self.ran[at].pid), at
        execs = self.execs.get(process)
        if execs:
            at = execs[0]
            return (process[0], self.ran[at].parent), at
        return None

    def _program_of(self, process: tuple[str, str], order: int) -> Exec | None:
        node, at = process, order
        for _ in range(LINEAGE_DEPTH):
            execs = self.execs.get(node, [])
            before = bisect_right(execs, at)
            if before:
                return self.ran[execs[before - 1]]
            link = self._parent(node, at)
            if link is None:
                return None
            node, at = link
        return None


def _mark(one: Exec) -> tuple[str, str, str] | None:
    for index, argument in enumerate(one.argv[:-1]):
        if argument in (TYPED, IDLE) and one.argv[index + 1].isdigit():
            line = one.argv[index + 2].strip() if len(one.argv) > index + 2 else ""
            return argument, one.argv[index + 1], line
    return None


LIST_OPERATORS = frozenset({";", "&&", "||", "&", ";;", "\n"})


def _lists_commands(line: str) -> bool:
    if "\n" in line:
        return True
    try:
        tokens = list(shlex.shlex(line, posix=True, punctuation_chars=True))
    except ValueError:
        return True
    return any(token in LIST_OPERATORS for token in tokens)


def _login_start(one: Exec) -> bool:
    return tuple(one.argv) in LOGIN_START or one.arguments_lost and _named(one.exe) in LOGIN_START_PROGRAMS


def _shell_name(one: Exec) -> bool:
    return _named(one.exe) in SHELLS or bool(one.argv) and _named(one.argv[0]) in SHELLS


def _operands(one: Exec) -> list[str]:
    return [argument for argument in one.argv[1:] if not argument.startswith("-")]


def _interactive_shell(one: Exec) -> bool:
    return _shell_name(one) and "-c" not in one.argv[1:] and not _operands(one)


def _shell_handler(one: Exec) -> bool:
    started = _as_started(one)
    return bool(started) and PurePosixPath(started[0]).name in SHELL_HANDLERS


def _runs_a_command_string(one: Exec) -> bool:
    return _shell_name(one) and "-c" in one.argv[1:]


def _runs_a_system_script(one: Exec) -> bool:
    operands = _operands(one)
    return _shell_name(one) and "-c" not in one.argv[1:] and bool(operands) and operands[0].startswith(SYSTEM_DIRS)


def _shell_of_its_own(one: Exec) -> bool:
    return _shell_name(one) and not _runs_a_system_script(one)


def _repeats(started: tuple[str, ...], launcher: tuple[str, ...]) -> bool:
    if not started or len(launcher) <= len(started):
        return False
    tail = launcher[-len(started):]
    return _named(tail[0]) == _named(started[0]) and tail[1:] == started[1:]


def _shown(one: Exec) -> str:
    return shlex.join(_as_started(one)) or one.exe


def _as_started(one: Exec) -> tuple[str, ...]:
    if not one.comm or not one.argv or _named(one.argv[0]) == one.comm:
        return one.argv
    script = next((index for index, argument in enumerate(one.argv) if _named(argument) == one.comm), None)
    if script is None:
        return one.argv
    path = one.argv[script]
    shown = PurePosixPath(path).name if path.startswith(SYSTEM_DIRS) else path
    return (shown, *one.argv[script + 1:])


def _named(argument: str) -> str:
    return PurePosixPath(argument).name[:COMM_LENGTH]


def _argument(arguments: dict[str, str], index: int) -> str:
    whole = arguments.get(f"a{index}")
    if whole is not None:
        return _decoded(whole)
    pieces, part = [], 0
    while (piece := arguments.get(f"a{index}[{part}]")) is not None:
        pieces.append(_decoded(piece))
        part += 1
    return "".join(pieces)


def _hex_number(raw: str) -> int | None:
    try:
        return int(raw, 16)
    except ValueError:
        return None


def _decoded(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        return raw[1:-1]
    try:
        return bytes.fromhex(raw).decode(errors="replace")
    except ValueError:
        return raw


def _unquoted(raw: str) -> str:
    return raw[1:-1] if len(raw) >= 2 and raw[0] == raw[-1] == '"' else raw


def _run_dir(run_id: int) -> str:
    return f"{RUNS}/{int(run_id)}"


def start_run(box, run_id: int, argv: list[str]) -> None:
    folder = _run_dir(run_id)
    _ran(box, (
        f"set -e; rm -rf {folder}; mkdir -p {folder}; cd {folder}; "
        f"setsid nohup sh -c '\"$@\" >{folder}/output 2>&1; echo $? > {folder}/exit; "
        f"{notices.command(notices.RUN_EXITED, str(int(run_id)))}' sh {shlex.join(argv)} "
        f"</dev/null >/dev/null 2>&1 & echo $! > {folder}/pid"
    ), f"start run {run_id}")


def run_output(box, run_id: int, offset: int = 0, limit: int = OUTPUT_LIMIT) -> RunOutput:
    folder = _run_dir(run_id)
    said = _ran(box, (
        f"[ -d {folder} ] || {{ echo cr.run=missing; exit 0; }}; "
        f"cat {folder}/exit 2>/dev/null | sed 's/^/cr.exit=/'; printf 'cr.output=\\n'; "
        f"tail -c +{int(offset) + 1} {folder}/output 2>/dev/null | head -c {int(limit)}"
    ), f"hand over run {run_id}").content
    if said.startswith(b"cr.run=missing"):
        raise NotFound(f"no run {run_id} on the box", code="unknown_run")
    head, _, tail = said.partition(b"cr.output=\n")
    exit_line = next((line for line in head.decode(errors="replace").splitlines() if line.startswith("cr.exit=")), "")
    code = exit_line.removeprefix("cr.exit=").strip()
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    output = decoder.decode(tail, final=bool(exit_line) and len(tail) < int(limit))
    return RunOutput(output=output, offset=int(offset) + len(tail) - len(decoder.getstate()[0]), done=bool(exit_line),
                     exit_code=int(code) if code.lstrip("-").isdigit() else None)


def run_answers(box, run_ids: Iterable[int], limit: int = ANSWER_LIMIT) -> dict[int, RunAnswer]:
    listed = " ".join(str(int(one)) for one in run_ids)
    if not listed:
        return {}
    said = _ran(box, (
        f"for run in {listed}; do folder={RUNS}/$run; [ -f $folder/output ] || continue; "
        f"ended=$(date -r $folder/exit +%s.%N 2>/dev/null || echo -); "
        f"size=$(stat -c %s $folder/output); [ $size -le {int(limit)} ] || size={int(limit)}; "
        f"printf 'cr.run=%s %s %s\\n' $run $ended $size; head -c $size $folder/output; done"
    ), "hand over the runs' answers", timeout=120.0)
    return parsed_answers(said.content)


def parsed_answers(raw: bytes) -> dict[int, RunAnswer]:
    found: dict[int, RunAnswer] = {}
    rest = raw
    while rest.startswith(ANSWER_HEAD):
        head, _, rest = rest.partition(b"\n")
        run, ended, size = head[len(ANSWER_HEAD):].decode("ascii", "replace").split()
        found[int(run)] = RunAnswer(output=rest[:int(size)], ended_at=None if ended == "-" else
                                    datetime.fromtimestamp(float(ended), tz=timezone.utc))
        rest = rest[int(size):]
    return found


def mark_command_record(box) -> None:
    ran = box([HEARTBEAT_PROGRAM])
    if not ran.ok:
        raise AttackerUnavailable(f"the box could not mark its command record: {ran.output.strip()[:200]}")


def stop_run(box, run_id: int) -> None:
    folder = _run_dir(run_id)
    _ran(box, (
        f"[ -f {folder}/pid ] || exit 0; pid=$(cat {folder}/pid); "
        f"kill -TERM -$pid 2>/dev/null; pkill -TERM -s $pid 2>/dev/null; kill -TERM $pid 2>/dev/null; true; "
        f"[ -f {folder}/exit ] || echo 143 > {folder}/exit"
    ), f"stop run {run_id}")


LEAVE_FROM = (
    "route=$(ip route show default | head -n 1 | sed 's/ src [^ ]*//'); "
    "[ -z \"$route\" ] || ip route replace $route src \"$leaving\"; "
)
WEAR_ORIGIN = (
    "set -e; /usr/local/sbin/set-origin \"$1\"; . /etc/slot.env; leaving=${1:-$INTERNET_ADDRESS}; "
    + LEAVE_FROM +
    "shipped=$(iptables -t nat -S ORIGIN-SNAT | sed -n 's/^-A ORIGIN-SNAT \\(.*\\) -j RETURN$/\\1/p' | head -n 1); "
    "[ -z \"$shipped\" ] || iptables -t nat -R ORIGIN-SNAT 1 $shipped -j SNAT --to-source \"$INTERNET_ADDRESS\""
)


def wear_origin(chosen: dict, box) -> None:
    ran = box(["sudo", "sh", "-c", WEAR_ORIGIN, "wear-origin", chosen["source_ip"]])
    if not ran.ok:
        raise AttackerUnavailable(
            f"the box could not wear {chosen['source_ip']}: {ran.output.strip()[:200]}"
        )

def hold_origins(box, addresses: Iterable[str]) -> None:
    held = " ".join(shlex.quote(f"{address}/32") for address in addresses)
    script = (
        ". /etc/slot.env; "
        "dev=$(ip -o -4 addr show | awk -v wanted=\"$INTERNET_ADDRESS\" "
        "'{ split($4, held, \"/\") } held[1] == wanted { print $2; exit }'); "
        "[ -n \"$dev\" ] || { echo \"no NIC holds $INTERNET_ADDRESS\" >&2; exit 1; }; "
        "sysctl -qw \"net.ipv4.conf.$dev.promote_secondaries=1\"; "
        "leaving=$INTERNET_ADDRESS; " + LEAVE_FROM +
        "for one in $(ip -o -4 addr show dev \"$dev\" | awk '{ print $4 }'); do "
        "[ \"${one%/*}\" = \"$INTERNET_ADDRESS\" ] || ip addr del \"$one\" dev \"$dev\"; done; "
        f"for one in {held}; do ip addr replace \"$one\" dev \"$dev\" || exit 1; done"
    )
    ran = box(["sudo", "sh", "-c", script])
    if not ran.ok:
        raise AttackerUnavailable(f"the box could not hold the round's origins: {ran.output.strip()[:200]}")


def attach_peer(box, server_private_key: str, peer_public_key: str, peer_address: str, own_address: str) -> None:
    ran = box(["sudo", "/usr/local/sbin/set-peer", peer_public_key, f"{peer_address}/32", own_address],
              stdin=server_private_key)
    if not ran.ok:
        raise AttackerUnavailable(f"the box could not take the learner's tunnel: {ran.output.strip()[:200]}")


def detach_peer(box) -> None:
    ran = box(["sudo", "/usr/local/sbin/set-peer"])
    if not ran.ok:
        raise AttackerUnavailable(f"the box could not drop the learner's tunnel: {ran.output.strip()[:200]}")


SQLMAP_RUNS = "/tmp/sqlmap-runs"


def _as_root(script: str) -> list[str]:
    return ["sudo", "sh", "-c", script]

def _ran(box, script: str, what: str, stdin: str | None = None, timeout: float = 60.0):
    ran = box(_as_root(script), stdin=stdin, timeout=timeout)
    if not ran.ok:
        raise AttackerUnavailable(f"the box could not {what}: {ran.output.strip()[-300:]}")
    return ran

LEARNER_ACCOUNT = "kali"
