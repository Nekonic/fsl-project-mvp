from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from urllib.parse import urlencode, urlsplit

from django.db import transaction
from django.utils import timezone

from cr import errors
from cr.config import configured
from domain.missions import MissionLine
from domain.scoring.fall import Answer
from domain.round_rules import Phase
from domain.traffic import sent_from_a_browser
from domain.types import (
    ACTION_CASE,
    ACTION_ORIGIN_REQUEST,
    CORRELATION_MARKER,
    CORRELATION_WINDOW,
    ActionRecord,
    SentRequest,
)
from sandbox import jump
from sandbox import attacker as box
from sandbox import customers, edge
from sandbox.substrate import allocation_range, range_of
from scoring import losses as referee
from telemetry import command_log, edge_log
from telemetry import events as log
from telemetry.models import AccessCursor
from training.attack import cases as firing
from training.attack import missions as mission_lines
from training.attack import origins, tools
from training.models import Action, Allocation, Origin, Player, Round, ToolRun

ATTACKER = box.ATTACKER_ROLE
CUSTOMERS = customers.CUSTOMERS_ROLE
PROXY = "proxy"
REQUEST_TIMEOUT = 30
BODY_LIMIT = 262144
SELF_MARKING_TOOLS = ("curl", "sqlmap")
STOPPED_EXIT = 143
TOOL_ARGS_SCHEMA = {"type": "array", "maxItems": tools.MOST_ARGS,
                    "items": {"type": "string", "maxLength": tools.LONGEST_ARG}}
HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")
SET_BY_PLATFORM = {tools.MARKER_HEADER.lower(), "host", "content-length"}
REQUEST_METHODS = tools.REQUEST_METHODS
MOST_ARGS = tools.MOST_ARGS
LONGEST_ARG = tools.LONGEST_ARG


@dataclass(frozen=True)
class Brief:
    title: str
    summary: str
    body: str


@dataclass(frozen=True)
class Target:
    public_url: str
    hosts: tuple[str, ...]


@dataclass(frozen=True)
class ObjectiveLine:
    key: str
    name: str
    state: str
    penalty: bool = False


@dataclass(frozen=True)
class State:
    round: int
    matchup: str
    phase: str
    started: datetime | None
    ends_at: datetime | None
    end_reason: str
    brief: Brief
    target: Target
    objectives: tuple[ObjectiveLine, ...]
    origins: tuple[origins.OriginLine, ...]
    remaining: origins.Remaining
    takes_loot: bool
    missions: tuple[MissionLine, ...] = ()


@dataclass(frozen=True)
class LastFired:
    at: datetime
    status: int | None
    run: int | None
    running: bool
    exit_code: int | None
    stopped_by: str | None


@dataclass(frozen=True)
class CaseEntry:
    case: str
    kind: str
    malicious: bool
    title: str
    last: LastFired | None = None


@dataclass(frozen=True)
class Sent:
    action: int | None
    marker: str
    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes
    truncated: bool
    source_ip: str
    started: datetime
    ended: datetime


@dataclass(frozen=True)
class Fired:
    action: int
    run: int | None
    status: int | None
    marker: str


@dataclass(frozen=True)
class CustomerSent:
    case: str
    marker: str
    status: int
    source_ip: str
    method: str
    path: str
    started: datetime
    ended: datetime


@dataclass(frozen=True)
class ToolSpec:
    tool: str
    args_schema: dict


@dataclass(frozen=True)
class RunLine:
    run: int
    tool: str
    started: datetime
    ended: datetime | None
    exit_code: int | None
    stopped_by: str | None


@dataclass(frozen=True)
class Tools:
    tools: tuple[ToolSpec, ...]
    runs: tuple[RunLine, ...]


@dataclass(frozen=True)
class Started:
    run: int
    action: int


@dataclass(frozen=True)
class RunPage:
    output: str
    offset: int
    done: bool
    exit_code: int | None
    stopped_by: str | None


@dataclass(frozen=True)
class LostObjective:
    key: str
    name: str


@dataclass(frozen=True)
class LootRow:
    username: str
    verdict: str


@dataclass(frozen=True)
class Looted:
    lost: bool
    objective: LostObjective | None
    objectives: tuple[LostObjective, ...] = ()
    matched: int = 0
    refused: str | None = None
    blank: int = 0
    blank_usernames: int = 0
    rows: tuple[LootRow, ...] = ()


@dataclass(frozen=True)
class Ssh:
    port: int
    user: str
    private_key: str
    expires_at: datetime | None
    target_host: str
    target_user: str


@dataclass(frozen=True)
class Terminal:
    ws_url: str | None
    ssh: Ssh | None


def new_marker() -> str:
    return uuid.uuid4().hex


def phase_allows_writes(found: Round) -> None:
    if found.phase in (Phase.CREATED.value, Phase.STARTING.value):
        raise errors.Conflict(code="round_not_started")
    if found.phase == Phase.ENDED.value:
        raise errors.Conflict(code="round_closed")


def writable(found: Round) -> None:
    phase_allows_writes(found)
    origins.allow_writes(found)


def spend_by_deny(found: Round, files: Mapping[str, str], at: datetime) -> int:
    fallen = origins.spent_by_deny(found, files, at)
    origins.announce(found, fallen)
    return len(fallen)


def next_origin(found: Round, player: Player) -> origins.Remaining:
    writable(found)
    leaving = origins.wearing(found)
    following = origins.following_of(origins.rows(found))
    if following is None:
        return origins.remaining(found)
    return wear_instead(found, leaving, following.ip)


def choose_origin(found: Round, player: Player, ip: str) -> origins.Remaining:
    writable(found)
    leaving = origins.wearing(found)
    chosen = origins.choosable(found, ip)
    if chosen.pk == leaving.pk:
        return origins.remaining(found)
    return wear_instead(found, leaving, chosen.ip)


def wear_instead(found: Round, leaving: Origin, ip: str) -> origins.Remaining:
    reached = range_of(found)
    moved, refused = origins.switch(found, reached, leaving, ip)
    if moved:
        stop_runs(found, "origin_left", reached)
    if refused:
        raise refused[0]
    return origins.remaining(found)


def remaining(found: Round) -> origins.Remaining:
    return origins.remaining(found)


def site_url(found: Round) -> str:
    return f"https://{host_of(found, None)}"


def target_url(found: Round, path: str, query: Mapping[str, str] | None = None) -> str:
    joined = f"{site_url(found)}{path}"
    if query:
        joined += ("&" if "?" in path else "?") + urlencode(dict(query))
    return joined


def host_of(found: Round, host: str | None) -> str:
    hosts = list(found.snapshot["wargame"]["hosts"])
    if host is None:
        return hosts[0]
    if host not in hosts:
        raise errors.Invalid(code="invalid_choice", path="host")
    return host


def checked_path(path: str) -> str:
    if not isinstance(path, str) or not path.startswith("/") or any(ord(char) <= 0x20 or ord(char) == 0x7F
                                                                     for char in path):
        raise errors.Invalid(code="invalid", path="path")
    return path


def checked_headers(given: Mapping[str, str] | None) -> dict[str, str]:
    kept = {}
    for name, value in dict(given or {}).items():
        if not HEADER_NAME.fullmatch(str(name)):
            raise errors.Invalid(code="invalid", path=f"headers.{name}")
        if any(char in str(value) for char in "\r\n\0"):
            raise errors.Invalid(code="invalid", path=f"headers.{name}")
        if name.lower() not in SET_BY_PLATFORM:
            kept[name] = str(value)
    return kept


def sent_over(runner, method: str, url: str, headers: dict[str, str], body: str | bytes | None,
              interface: str = "", as_customer: bool = False, largest: int | None = None):
    argv = tools.request_argv(method, url, headers, body is not None, REQUEST_TIMEOUT, interface, largest)
    command = customers.as_customer(argv) if as_customer else argv
    started = timezone.now()
    ran = runner(command, stdin=body, timeout=REQUEST_TIMEOUT + 10)
    answer = replace(tools.answered(ran.content), whole=ran.ok)
    if not answer.status:
        refused = customers.CustomersUnavailable if as_customer else box.AttackerUnavailable
        raise refused(f"the request never reached the target from the box: {ran.output[-200:]}")
    return answer, started, timezone.now()


def recorded_body(body: str | bytes | None) -> str | None:
    return body.decode("utf-8", "replace") if isinstance(body, bytes) else body


def send(found: Round, player: Player, method: str, path: str, host: str | None = None,
         query: Mapping[str, str] | None = None, headers: Mapping[str, str] | None = None,
         body: str | bytes | None = None, kind: str = "request", body_limit: int = BODY_LIMIT) -> Sent:
    writable(found)
    worn = origins.wearing(found)
    reached = range_of(found)
    chosen, marker = host_of(found, host), new_marker()
    path = checked_path(path)
    kept = checked_headers(headers)
    given = {**kept, "Host": chosen, tools.MARKER_HEADER: marker}
    answer, started, ended = sent_over(reached.runner(ATTACKER), method, target_url(found, path, query), given, body)
    action = Action.objects.create(round=found, player=player, kind=kind, marker=marker, correlation=CORRELATION_MARKER,
                                   source_ip=worn.ip, started=started, ended=ended,
                                   meta={"method": method, "path": path, "host": chosen, "status": answer.status,
                                         "query": dict(query or {}), "headers": kept, "body": recorded_body(body),
                                         **values_held(found, answer.body.decode("utf-8", "replace"))})
    log.append(found.pk, "action.sent", {"action": action.pk, "kind": kind, "status": answer.status},
               player_side="attack")
    return Sent(action=action.pk, marker=marker, status=answer.status, headers=answer.headers,
                body=answer.body[:body_limit], truncated=len(answer.body) > body_limit, source_ip=worn.ip,
                started=started, ended=ended)


def send_as_customer(found: Round, source_ip: str, method: str, path: str, host: str | None = None,
                     query: Mapping[str, str] | None = None, headers: Mapping[str, str] | None = None,
                     body: str | bytes | None = None, marker: str | None = None,
                     body_limit: int = BODY_LIMIT) -> Sent:
    if source_ip in origins.attack_ips(found):
        raise errors.Invalid(code="invalid", path="source_ip")
    reached = range_of(found)
    chosen, marker = host_of(found, host), marker or new_marker()
    given = {**checked_headers(headers), "Host": chosen, tools.MARKER_HEADER: marker}
    answer, started, ended = sent_over(reached.runner(CUSTOMERS), method, target_url(found, checked_path(path), query),
                                       given, body, interface=source_ip, as_customer=True)
    return Sent(action=None, marker=marker, status=answer.status, headers=answer.headers,
                body=answer.body[:body_limit], truncated=len(answer.body) > body_limit, source_ip=source_ip,
                started=started, ended=ended)


def declared_cases(found: Round) -> list[dict[str, Any]]:
    if not found.snapshot.get("wargame"):
        raise errors.Conflict(code="round_not_started")
    return [dict(case) for case in found.snapshot.get("cases") or ()]


def last_fired(found: Round) -> dict[str, LastFired]:
    latest: dict[str, LastFired] = {}
    for action in (Action.objects.filter(round=found, kind=ACTION_CASE, malicious=True).select_related("run")
                   .order_by("id")):
        run = getattr(action, "run", None)
        latest[action.case_id] = LastFired(
            at=action.started, status=(action.meta or {}).get("status"), run=run.pk if run else None,
            running=bool(run and run.ended is None), exit_code=run.exit_code if run else None,
            stopped_by=run.stopped_by if run else None)
    return latest


def catalog(found: Round) -> tuple[CaseEntry, ...]:
    fired = last_fired(found)
    return tuple(CaseEntry(case=case["name"], kind="tool" if tools.is_tool_case(case) else "http", malicious=True,
                           title=str(case.get("title") or case["name"]), last=fired.get(case["name"]))
                 for case in declared_cases(found) if case.get("malicious") is True)


def case_of(found: Round, name: str, malicious: bool) -> dict[str, Any]:
    chosen = next((case for case in declared_cases(found)
                   if case["name"] == name and bool(case.get("malicious")) is malicious), None)
    if chosen is None:
        raise errors.NotFound(code="unknown_case", path="case")
    return chosen


SITE = "{site}"


def on_site(case: dict[str, Any], host: str) -> dict[str, Any]:
    spec = dict(case["request"])
    spec["headers"] = {**{name: value.replace(SITE, host) if isinstance(value, str) else value
                          for name, value in dict(spec.get("headers") or {}).items()}, "Host": host}
    return dict(case, request=spec)


def fire_case(found: Round, player: Player, name: str) -> Fired:
    writable(found)
    case = case_of(found, name, malicious=True)
    worn = origins.wearing(found)
    marker = new_marker()
    if tools.is_tool_case(case):
        argv = tools.tool_argv(dict(case, case_id=marker, correlation=CORRELATION_MARKER),
                               site_url(found), box.SQLMAP_RUNS)
        begun = start_run(found, player, worn, marker, ACTION_CASE, case["tool"], argv, case=case)
        return Fired(action=begun.action, run=begun.run, status=None, marker=marker)
    settings, reached = configured(), range_of(found)
    launch = box.launch_with(reached.launcher(worn.origin_id), settings.box)
    started = timezone.now()
    case = on_site(case, host_of(found, None))
    ran = firing.fire(case, launch, site_url(found), marker=marker, keep_answer=True)
    status = tools.status(ran.output) or None
    unanswered = {"curl_exit": ran.exit_code} if ran.exit_code else {}
    action = Action.objects.create(round=found, player=player, kind=ACTION_CASE, case_id=case["name"], malicious=True,
                                   expect=case.get("expect"), marker=marker, correlation=CORRELATION_MARKER,
                                   source_ip=worn.ip, started=started, ended=timezone.now(),
                                   meta={**firing.case_meta(case), "status": status, **unanswered,
                                         **values_held(found, ran.output)})
    log.append(found.pk, "action.sent", {"action": action.pk, "kind": ACTION_CASE, "status": status},
               player_side="attack")
    return Fired(action=action.pk, run=None, status=status, marker=marker)


def fire_benign(found: Round, name: str, source_ip: str, agent: str) -> CustomerSent:
    if source_ip in origins.attack_ips(found):
        raise errors.Invalid(code="invalid", path="source_ip")
    case = on_site(case_of(found, name, malicious=False), host_of(found, None))
    case["request"]["headers"] = sent_from_a_browser(case["request"]["headers"], agent)
    reached, marker = range_of(found), new_marker()
    runner = reached.runner(CUSTOMERS)

    def launch(argv: list[str], timeout: float = firing.TOOL_TIMEOUT):
        return runner(customers.as_customer([argv[0], "--interface", source_ip, *argv[1:]]), timeout=timeout)

    started = timezone.now()
    ran = firing.fire(case, launch, site_url(found), marker=marker)
    return CustomerSent(case=name, marker=marker, status=tools.status(ran.output), source_ip=source_ip,
                        method=case["request"].get("method", "GET"), path=case["request"]["path"], started=started,
                        ended=timezone.now())


def tool_list(found: Round) -> Tools:
    runs = ToolRun.objects.filter(action__round=found).order_by("id")
    return Tools(tools=tuple(ToolSpec(tool=tool, args_schema=TOOL_ARGS_SCHEMA) for tool in tools.FREE_TOOLS),
                 runs=tuple(RunLine(run=run.pk, tool=run.tool, started=run.started, ended=run.ended,
                                    exit_code=run.exit_code, stopped_by=run.stopped_by) for run in runs))


def start_run(found: Round, player: Player, worn: Origin, marker: str, kind: str, tool: str, argv: list[str],
              case: Mapping[str, Any] | None = None, correlation: str = CORRELATION_MARKER) -> Started:
    started = timezone.now()
    with transaction.atomic():
        action = Action.objects.create(
            round=found, player=player, kind=kind, case_id=case["name"] if case else None,
            malicious=True if case else None, expect=case.get("expect") if case else None, marker=marker,
            correlation=correlation, source_ip=worn.ip, started=started, ended=started,
            meta={"tool": tool, "args": argv[1:]})
        run = ToolRun.objects.create(action=action, tool=tool, argv=argv, started=started, output_path="")
        run.output_path = f"{box.RUNS}/{run.pk}/output"
        run.save(update_fields=["output_path"])
    try:
        box.start_run(range_of(found).runner(ATTACKER), run.pk, argv)
    except errors.Unavailable:
        finish(run, None, None)
        raise
    log.append(found.pk, "tool.started", {"run": run.pk, "tool": tool, "args": tools.shown_args(argv)},
               player_side="attack")
    return Started(run=run.pk, action=action.pk)


def start_tool(found: Round, player: Player, tool: str, args: list[str]) -> Started:
    writable(found)
    marker = new_marker()
    try:
        argv = tools.free_argv(tool, args, marker)
    except ValueError as refused:
        raise errors.Invalid(code="invalid", path="args") from refused
    worn = origins.wearing(found)
    correlation = CORRELATION_MARKER if tool in SELF_MARKING_TOOLS else CORRELATION_WINDOW
    return start_run(found, player, worn, marker, "tool", tool, argv, correlation=correlation)


def run_of(found: Round, run_id: int) -> ToolRun:
    run = ToolRun.objects.select_related("action").filter(pk=run_id, action__round=found).first()
    if run is None:
        raise errors.NotFound(code="unknown_run")
    return run


def finish(run: ToolRun, exit_code: int | None, stopped_by: str | None) -> None:
    ended = timezone.now()
    updated = ToolRun.objects.filter(pk=run.pk, ended=None).update(ended=ended, exit_code=exit_code,
                                                                   stopped_by=stopped_by)
    if not updated:
        return
    Action.objects.filter(pk=run.action_id).update(ended=ended)
    log.append(run.action.round_id, "tool.ended", {"run": run.pk, "exit_code": exit_code, "stopped_by": stopped_by},
               player_side="attack")
    run.refresh_from_db()


def tool_output(found: Round, run_id: int, after: int = 0) -> RunPage:
    run = run_of(found, run_id)
    said = box.run_output(range_of(found).runner(ATTACKER), run.pk, after)
    if said.done and run.ended is None:
        finish(run, said.exit_code, None)
    elif said.done and run.exit_code is None and said.exit_code is not None:
        ToolRun.objects.filter(pk=run.pk).update(exit_code=said.exit_code)
        run.exit_code = said.exit_code
    return RunPage(output=said.output, offset=said.offset, done=said.done or run.ended is not None,
                   exit_code=run.exit_code, stopped_by=run.stopped_by)


def stop_tool(found: Round, player: Player, run_id: int) -> None:
    writable(found)
    run = run_of(found, run_id)
    if run.ended is not None:
        return
    box.stop_run(range_of(found).runner(ATTACKER), run.pk)
    finish(run, STOPPED_EXIT, "player")


def stop_runs(found: Round, reason: str, reached=None) -> int:
    running = list(ToolRun.objects.select_related("action").filter(action__round=found, ended=None))
    if not running:
        return 0
    attacker = (reached or range_of(found)).runner(ATTACKER)
    for run in running:
        box.stop_run(attacker, run.pk)
        finish(run, STOPPED_EXIT, reason)
    return len(running)


def finished_runs(found: Round) -> int:
    running = list(ToolRun.objects.select_related("action").filter(action__round=found, ended=None))
    if not running:
        return 0
    attacker = range_of(found).runner(ATTACKER)
    done = 0
    for run in running:
        try:
            said = box.run_output(attacker, run.pk, limit=0)
        except errors.NotFound:
            continue
        if said.done:
            finish(run, said.exit_code, None)
            done += 1
    return done


def record_of(action: Action, sent: int = 1,
              logged: Sequence[edge_log.OriginRequest] = ()) -> ActionRecord:
    return ActionRecord(action_id=str(action.pk), kind=action.kind, marker=action.marker,
                        correlation=action.correlation, source_ip=action.source_ip, started_at=action.started,
                        ended_at=action.ended, case_id=action.case_id, malicious=action.malicious,
                        method=action.meta.get("method"), path=action.meta.get("path"),
                        status=own_status(action.meta), requests=sent,
                        sent=tuple(sent_request(one, action.marker) for one in logged))


def own_status(meta: Mapping[str, Any]) -> int | None:
    status = meta.get("status")
    return status if isinstance(status, int) and not isinstance(status, bool) and status else None


def sent_request(request: edge_log.OriginRequest, marker: str | None = None) -> SentRequest:
    return SentRequest(key=request.id if marker else request.marker, ip=request.ip, started=request.sent,
                       ended=request.logged_order, path=request.path, marker=marker, status=request.status or None)


def origin_record(request: edge_log.OriginRequest) -> ActionRecord:
    return ActionRecord(action_id=request.marker, kind=ACTION_ORIGIN_REQUEST, marker=request.marker,
                        correlation=CORRELATION_WINDOW, source_ip=request.ip, started_at=request.sent,
                        ended_at=request.logged_order, method=request.method, path=request.path,
                        status=request.status or None)


def logged_actions(found: Round) -> tuple[ActionRecord, ...]:
    return tuple(record_of(action) for action in Action.objects.filter(round=found))


def origin_records(found: Round) -> tuple[ActionRecord, ...]:
    return tuple(origin_record(request) for request in edge_log.origin_requests(found))


def actions(found: Round) -> tuple[ActionRecord, ...]:
    marked = edge_log.marked_requests(found)
    sent = tuple(record_of(action, len(marked.get(action.marker or "", ())), marked.get(action.marker or "", ()))
                 for action in Action.objects.filter(round=found))
    return sent + origin_records(found)


def running(found: Round) -> set[str]:
    return {str(pk) for pk in ToolRun.objects.filter(action__round=found, ended=None).values_list("action_id", flat=True)}


VALUES_HELD = "values_held"
ANSWERED_AT = "answered_at"


def values_held(found: Round, text: str) -> dict[str, list[str]]:
    held = referee.held_in(found, text)
    return {VALUES_HELD: held} if held else {}


def kept_answers(found: Round, at: datetime) -> list[Answer]:
    kept = []
    for action in Action.objects.filter(round=found, started__lte=at, run__isnull=True):
        if action.meta.get(VALUES_HELD) and action.ended <= at:
            kept.append(Answer(action.marker, action.ended, frozenset(action.meta[VALUES_HELD])))
    return kept + run_answers(found, at)


def run_answers(found: Round, at: datetime) -> list[Answer]:
    kept, unread = [], []
    for run in ToolRun.objects.select_related("action").filter(action__round=found, started__lte=at):
        meta = run.action.meta or {}
        if ANSWERED_AT in meta:
            kept.append(Answer(run.action.marker, datetime.fromisoformat(meta[ANSWERED_AT]),
                               frozenset(meta.get(VALUES_HELD) or ())))
        else:
            unread.append(run)
    if not unread:
        return kept
    try:
        read = box.run_answers(range_of(found).runner(ATTACKER), [run.pk for run in unread])
    except errors.Unavailable as failed:
        logger.warning("round %s: the box did not hand over the runs' answers: %s", found.pk, failed)
        return kept
    for run in unread:
        answer = read.get(run.pk)
        if answer is None:
            continue
        held = referee.held_in(found, answer.output.decode("utf-8", "replace"))
        if answer.ended_at is None:
            kept.append(Answer(run.action.marker, at, frozenset(held), going=True))
            continue
        ended = min(max(answer.ended_at, run.started), at)
        kept.append(Answer(run.action.marker, ended, frozenset(held)))
        Action.objects.filter(pk=run.action_id).update(
            meta={**run.action.meta, VALUES_HELD: held, ANSWERED_AT: ended.isoformat()})
    return kept


def submitted_actions(found: Round, at: datetime) -> tuple[ActionRecord, ...]:
    still = running(found)
    return tuple(replace(action, ended_at=at) if action.action_id in still else action
                 for action in logged_actions(found))


def submit_loot(found: Round, player: Player, value: Any) -> Looted:
    writable(found)
    at = timezone.now()
    verdict = referee.submit_loot(found, value, submitted_actions(found, at), at=at,
                                  answers=lambda: kept_answers(found, at))
    chosen = verdict.objective
    return Looted(lost=verdict.lost, objective=LostObjective(key=chosen.key, name=chosen.name) if chosen else None,
                  objectives=tuple(LostObjective(key=one.key, name=one.name) for one in verdict.fell), matched=verdict.matched,
                  refused=verdict.refused, blank=verdict.blank, blank_usernames=verdict.blank_usernames,
                  rows=tuple(LootRow(username=row.username, verdict=row.verdict) for row in verdict.rows))


logger = logging.getLogger(__name__)


def timed(found: Round, step: str, work: Callable[[], Any]) -> Any:
    began = time.monotonic()
    try:
        return work()
    finally:
        logger.info("round %s: attack terminal: %s took %.2f s", found.pk, step, time.monotonic() - began)


def terminal(found: Round, player: Player) -> Terminal:
    if found.phase == Phase.ENDED.value:
        return Terminal(ws_url=None, ssh=None)
    phase_allows_writes(found)
    if not origins.rows(found):
        timed(found, "filling the origin pool", lambda: origins.fill_pool(found))
    settings, reached = configured(), range_of(found)
    kali = timed(found, "reaching kali", lambda: box.kali_address(reached))
    access = timed(found, "granting the jump key",
                   lambda: jump.open_access(player.pk, kali, reached.runner(ATTACKER), box.LEARNER_ACCOUNT,
                                            settings.jump))
    return Terminal(ws_url=f"/vm-terminal/attack/{found.pk}/",
                    ssh=Ssh(port=access.port, user=access.user, private_key=access.private_key,
                            expires_at=found.ends_at or found.allocation.expires_at, target_host=access.target_host,
                            target_user=access.target_user))


def terminal_shell(player: Player) -> tuple[str, str]:
    grant = jump.granted(player.pk, configured().jump)
    if grant is None:
        raise errors.NotAPlayer()
    return grant.address, box.LEARNER_ACCOUNT


def revoke_terminal(found: Round) -> int:
    settings = configured()
    return sum(1 for player in Player.objects.filter(round=found, side="attack")
               if jump.close_access(player.pk, lambda: range_of(found).runner(ATTACKER), box.LEARNER_ACCOUNT,
                                    settings.jump) is not None)


def close(found: Round) -> None:
    try:
        origins.close_edge(found)
    finally:
        stop_runs(found, "round_end")
        revoke_terminal(found)


def shipped_until(found: Round) -> datetime | None:
    if found.started is None:
        return None
    settled = timezone.now() - command_log.SETTLE
    return min(settled, found.ended) if found.ended else settled


def mark_command_record(found: Round) -> None:
    box.mark_command_record(range_of(found).runner(ATTACKER))


def received(found: Round) -> box.Shipped:
    return box.shipped(command_log.records(found.allocation.slot or 0, found.started, timezone.now()))


def read_commands(found: Round) -> int:
    until = shipped_until(found)
    if until is None or until <= found.started:
        return 0
    shipped = received(found)
    closed = found.ended is not None and timezone.now() - command_log.SETTLE >= found.ended
    held, _ = AccessCursor.objects.get_or_create(allocation=found.allocation)
    kept = held.cursor.get("commands", {}).get(str(found.pk))
    read = kept if isinstance(kept, dict) else {"at": kept}
    seen = datetime.fromisoformat(read["at"]) if read.get("at") else None
    told, named = set(read.get("stopped") or ()), set(read.get("unmarked") or ())
    fresh = [command for command in box.within(shipped.commands, found.started, until)
             if seen is None or command.at > seen]
    stopped = [stop for stop in box.stops(shipped.heartbeats, found.started, until, closed)
               if stop.since.isoformat() not in told]
    unmarked = [shell for shell in box.unmarked_within(shipped, found.started, until)
                if f"{shell.session}@{shell.since.isoformat()}" not in named]
    for command in fresh:
        log.append(found.pk, "command.run", {"command": command.text, "ran_at": command.at.isoformat(),
                                             "session": command.session,
                                             **({"typed": command.typed, "line": command.line, "whole": command.whole}
                                                if command.line else {})}, player_side="attack")
    for stop in stopped:
        log.append(found.pk, "commands.stopped", {"since": stop.since.isoformat(),
                                                  "until": stop.until.isoformat() if stop.until else None},
                   player_side="attack")
    for shell in unmarked:
        log.append(found.pk, "commands.unmarked", {"since": shell.since.isoformat(), "session": shell.session},
                   player_side="attack")
    if seen is None or until > seen or stopped or unmarked:
        moved = {"at": max(until, seen).isoformat() if seen else until.isoformat(),
                 "stopped": sorted(told | {stop.since.isoformat() for stop in stopped}),
                 "unmarked": sorted(named | {f"{shell.session}@{shell.since.isoformat()}" for shell in unmarked})}
        origins.keep_cursor(held, "commands", lambda kept: {**(kept or {}), str(found.pk): moved})
    return len(fresh)


def state(found: Round) -> State:
    held = origins.rows(found)
    wargame = found.snapshot.get("wargame") or {}
    problem = found.snapshot.get("problem") or {"title": wargame.get("name", "")}
    return State(
        round=found.pk, matchup=found.matchup, phase=found.phase, started=found.started, ends_at=found.ends_at,
        end_reason=found.end_reason,
        brief=Brief(title=problem.get("title", ""), summary=problem.get("summary", ""), body=problem.get("body", "")),
        target=Target(public_url=wargame.get("public_url", ""), hosts=tuple(wargame.get("hosts") or ())),
        objectives=tuple(ObjectiveLine(key=one.key, name=one.name, state=one.state, penalty=one.penalty)
                         for one in referee.objectives(found)),
        origins=origins.lines(held), remaining=origins.remaining_of(held),
        takes_loot=bool(wargame) and referee.takes_loot(found),
        missions=mission_lines.lines(found))


def note_missions(found: Round) -> int:
    return mission_lines.note_done(found)


@dataclass(frozen=True)
class Probed:
    case: str
    marker: str
    request: dict | None
    status: int
    body: str
    output: str
    source_ip: str
    started: datetime
    ended: datetime
    moved: str = ""
    whole: bool = True


def start_customers(found: Round, plan: Mapping[str, Any]) -> bool:
    return customers.run(range_of(found).runner(CUSTOMERS), json.dumps(dict(plan)))


def stop_customers(found: Round) -> None:
    customers.stop(range_of(found).runner(CUSTOMERS))


def customer_records(found: Round, offset: int, limit: int) -> str:
    return customers.records(range_of(found).runner(CUSTOMERS), offset, limit)


def probe_request(prepared, host: str) -> dict:
    found = urlsplit(prepared.url)
    body = prepared.body.decode() if isinstance(prepared.body, bytes) else prepared.body
    headers = {name: value for name, value in prepared.headers.items()
               if name.lower() not in SET_BY_PLATFORM}
    return {"method": prepared.method, "host": host, "path": found.path + (f"?{found.query}" if found.query else ""),
            "headers": headers, **({"body": body} if body is not None else {})}


def fire_probe(allocation: Allocation, wargame: Mapping[str, Any], case: Mapping[str, Any], marker: str) -> Probed:
    settings, reached = configured(), allocation_range(allocation)
    offered = box.find(reached.describe(), None, settings.box)
    edge.admit(reached.runner(settings.edge.role), [offered["source_ip"]], settings.edge)
    box.wear_origin(offered, reached.runner(PROXY))
    started = timezone.now()
    if tools.is_tool_case(dict(case)):
        launch = box.launch_with(reached.launcher(offered["id"]), settings.box)
        ran = firing.fire(dict(case), launch, f"https://{list(wargame['hosts'])[0]}", runs=box.SQLMAP_RUNS,
                          marker=marker)
        return Probed(case=case["name"], marker=marker, request=None, status=0, body="", output=ran.output,
                      source_ip=offered["source_ip"], started=started, ended=timezone.now())
    attacker = reached.runner(ATTACKER)

    def launch(argv: list[str], timeout: float = firing.request_timeout(case)):
        return attacker(argv, timeout=timeout)

    return probed_over(attacker, launch, case, list(wargame["hosts"])[0], marker, offered["source_ip"])


def fire_benign_probe(allocation: Allocation, wargame: Mapping[str, Any], case: Mapping[str, Any],
                      marker: str, largest: int | None = None) -> Probed:
    settings, reached = configured(), allocation_range(allocation)
    serving = customers.customer_origins(reached.describe(), settings.box)
    if not serving:
        raise customers.CustomersUnavailable("the stack offers no customer address")
    source_ip = serving[0]["addresses"][0]
    runner = reached.runner(CUSTOMERS)

    def launch(argv: list[str], timeout: float = firing.request_timeout(case)):
        return runner(customers.as_customer([argv[0], "--interface", source_ip, *argv[1:]]), timeout=timeout)

    return probed_over(runner, launch, case, list(wargame["hosts"])[0], marker, source_ip, True, largest)


def probed_over(runner, launch, case: Mapping[str, Any], host: str, marker: str, source_ip: str,
                as_customer: bool = False, largest: int | None = None) -> Probed:
    hosted = tools.apply_prefetch(on_site(dict(case), host), f"https://{host}", launch,
                                  firing.request_timeout(case), marker=marker)
    prepared = firing.build_request(hosted, f"https://{host}", marker=marker)
    request = probe_request(prepared, host)
    answer, started, ended = sent_over(runner, prepared.method, prepared.url,
                                       {**request["headers"], "Host": host, tools.MARKER_HEADER: marker},
                                       request.get("body"), interface=source_ip if as_customer else "",
                                       as_customer=as_customer, largest=largest)
    return Probed(case=case["name"], marker=marker, request=request, status=answer.status,
                  body=answer.body.decode("utf-8", "replace"), output="", source_ip=source_ip, started=started,
                  ended=ended, moved=next((value for name, value in answer.headers if name.lower() == "location"), ""),
                  whole=answer.whole)
