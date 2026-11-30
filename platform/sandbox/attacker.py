from __future__ import annotations

import re
import shlex
from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

from cr.config import BoxConfig
from cr.errors import NotFound
from sandbox.runner import RangeUnavailable

ATTACKER_ROLE = "attacker"
RUNS = "/var/lib/cr-runs"
OUTPUT_LIMIT = 65536
COMMANDS_KEY = "commands"
HEARTBEAT_KEY = "heartbeat"
MARK_KEY = "mark"
TYPED, IDLE = "typed", "idle"
COMM_LENGTH = 15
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


@dataclass(frozen=True)
class Stop:
    since: datetime
    until: datetime | None


@dataclass(frozen=True)
class Shipped:
    commands: tuple[Command, ...]
    heartbeats: tuple[datetime, ...]


@dataclass(frozen=True)
class RunOutput:
    output: str
    offset: int
    done: bool
    exit_code: int | None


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
            "target_url": config.target_url,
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
    ran = sorted((_exec(stamps[event], event.split(":", 1)[1], call, arguments.get(event) or {})
                  for event, call in calls.items()), key=lambda one: (one.at, int(one.serial)))
    return Shipped(commands=tuple(_typed(ran)),
                   heartbeats=tuple(one.at for one in ran if one.key == HEARTBEAT_KEY))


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


def _exec(at: datetime, serial: str, call: dict[str, str], arguments: dict[str, str]) -> Exec:
    count = int(arguments.get("argc", "0")) if arguments.get("argc", "0").isdigit() else 0
    argv = tuple(_argument(arguments, index) for index in range(count))
    return Exec(at=at, serial=serial, key=_unquoted(call.get("key", "")), pid=call.get("pid", ""),
                parent=call.get("ppid", ""), session=call.get("ses", ""), exe=_unquoted(call.get("exe", "")),
                comm=_unquoted(call.get("comm", "")), ran=call.get("success") == "yes", argv=argv)


def _typed(ran: list[Exec]) -> list[Command]:
    prompts = _prompt_marks(ran)
    counted: set[tuple[str, str]] = set()
    typed = []
    for one in ran:
        child = (one.session, one.pid)
        if one.key != COMMANDS_KEY or not one.ran or not one.pid.isdigit() or child in counted:
            continue
        if _forked_while_typed(prompts.get((one.session, one.parent), []), int(one.pid)):
            counted.add(child)
            typed.append(Command(at=one.at, session=one.session, text=shlex.join(_as_started(one)) or one.exe))
    return typed


def _prompt_marks(ran: list[Exec]) -> dict[tuple[str, str], list[tuple[int, str]]]:
    marks: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for one in ran:
        if one.key == MARK_KEY and len(one.argv) >= 2 and one.argv[-2] in (TYPED, IDLE) and one.pid.isdigit():
            marks.setdefault((one.session, one.argv[-1]), []).append((int(one.pid), one.argv[-2]))
    return {shell: sorted(listed) for shell, listed in marks.items()}


def _forked_while_typed(marks: list[tuple[int, str]], pid: int) -> bool:
    before = bisect_left(marks, (pid, ""))
    return before > 0 and marks[before - 1][1] == TYPED


def _as_started(one: Exec) -> tuple[str, ...]:
    if not one.comm or not one.argv or _named(one.argv[0]) == one.comm:
        return one.argv
    script = next((index for index, argument in enumerate(one.argv) if _named(argument) == one.comm), None)
    return one.argv if script is None else one.argv[script:]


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
        f"setsid nohup sh -c '\"$@\" >{folder}/output 2>&1; echo $? > {folder}/exit' sh {shlex.join(argv)} "
        f"</dev/null >/dev/null 2>&1 & echo $! > {folder}/pid"
    ), f"start run {run_id}")


def run_output(box, run_id: int, offset: int = 0, limit: int = OUTPUT_LIMIT) -> RunOutput:
    folder = _run_dir(run_id)
    said = _ran(box, (
        f"[ -d {folder} ] || {{ echo cr.run=missing; exit 0; }}; "
        f"cat {folder}/exit 2>/dev/null | sed 's/^/cr.exit=/'; printf 'cr.output=\\n'; "
        f"tail -c +{int(offset) + 1} {folder}/output 2>/dev/null | head -c {int(limit)}"
    ), f"hand over run {run_id}").output
    if said.startswith("cr.run=missing"):
        raise NotFound(f"no run {run_id} on the box", code="unknown_run")
    head, _, output = said.partition("cr.output=\n")
    exit_line = next((line for line in head.splitlines() if line.startswith("cr.exit=")), "")
    code = exit_line.removeprefix("cr.exit=").strip()
    return RunOutput(output=output, offset=int(offset) + len(output.encode()), done=bool(exit_line),
                     exit_code=int(code) if code.lstrip("-").isdigit() else None)


def stop_run(box, run_id: int) -> None:
    folder = _run_dir(run_id)
    _ran(box, (
        f"[ -f {folder}/pid ] || exit 0; pid=$(cat {folder}/pid); "
        f"kill -TERM -$pid 2>/dev/null; pkill -TERM -s $pid 2>/dev/null; kill -TERM $pid 2>/dev/null; true; "
        f"[ -f {folder}/exit ] || echo 143 > {folder}/exit"
    ), f"stop run {run_id}")


def wear_origin(chosen: dict, box) -> None:
    ran = box(["sudo", "/usr/local/sbin/set-origin", chosen["source_ip"]])
    if not ran.ok:
        raise AttackerUnavailable(
            f"the box could not wear {chosen['source_ip']}: {ran.output.strip()[:200]}"
        )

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
