from __future__ import annotations

import hashlib
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from django.utils import timezone

from cr import errors
from cr.config import configured
from domain import notes, shell
from domain.scoring.correlate import DetectionIndex
from domain.scoring.metrics import access_refusal, alerted_requests, request_cells, request_of, sent_to, waf_entry
from domain.traffic import readable_path
from domain.types import ACTION_ORIGIN_REQUEST, ENGINE_IDS, ENGINE_WAF, ActionRecord, DetectionRecord, SentRequest
from sandbox import crs
from scoring import losses
from scoring import score as referee
from telemetry import events as log
from telemetry import edge_log
from training.models import Action, Origin, Player, Round, RuleSet, ToolRun
from training.content import problems as content
from training.round import bot_runs

ATTACK, DEFENCE, BOTH = "attack", "defence", "both"
TOOL_STARTED = "tool.started"
TOOL_KINDS = (TOOL_STARTED, "tool.ended")
ATTACK_KINDS = ("tool.started", "tool.ended", "command.run", "commands.stopped", "origin.spent", "origin.switched",
                "loot.refused")
DEFENCE_KINDS = ("rule.applied", "rule.refused", "defence.mistake")
SHARED_KINDS = frozenset(name for name, kind in log.KINDS.items()
                         if kind.visible_to == log.BOTH and not name.startswith(("round.", "player.")))
ROUND_END = "round.ended"
ORIGIN_SWITCHED = "origin.switched"
ORIGIN_SPENT = "origin.spent"
REFUSED_BY = frozenset({"deny", "limit_req"})
DENIED_STATUS = "403"
LOST_LANES = frozenset({BOTH})
LOGGED_TO_THE_SECOND = timedelta(seconds=1)
TIMELINE_KINDS = frozenset(ATTACK_KINDS) | frozenset(DEFENCE_KINDS) | SHARED_KINDS | {ROUND_END}
LOOT_SUBMITTED = "loot.submitted"
CAUSES = frozenset({"case", "free_actions", "tool.started", "command.run", "origin.switched", "rule.applied",
                    LOOT_SUBMITTED})
BOTH_SIDES = log.Viewer(sides=log.SIDES)
ROW_ID_KEYS = ("kind", "lane", "at", "case", "origin", "ip", "engine", "rule", "version", "run", "key", "command",
               "session", "note", "text", "via")
SITE_PANE = "site"
ROW_ID_LENGTH = 8
SENT = "_sent"
MATCHED_SHOWN = 5
ACTIONS_SHOWN = 20
ACTION_DETAIL = ("method", "path", "status", "tool", "command")
COMMAND_RUN = "command.run"
COMMAND_CLOCK_SKEW = timedelta(seconds=2)
COMMAND_QUIET = timedelta(seconds=10)
COMMAND_STARTUP = timedelta(seconds=30)
COMMANDS_SHOWN = 8
TYPED_TOGETHER = timedelta(seconds=1)


def when(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


def events_of(found: Round) -> list[dict]:
    return log.every(found.pk, BOTH_SIDES, TIMELINE_KINDS)


def scored_matches(found: Round, acted: Sequence[ActionRecord],
                   seen: Sequence[DetectionRecord]) -> dict[str, list[DetectionRecord]]:
    kept, detections = referee.up_to_the_end(found, acted, seen)
    index = DetectionIndex.of(detections)
    return {action.marker: list(index.matching(action.as_case())) for action in kept if action.marker}


def alerts_of(matches: Mapping[str, list[DetectionRecord]]) -> dict[str, int]:
    return {marker: alerted_requests(matched) for marker, matched in matches.items()}


def refusals_in(held: Iterable[DetectionRecord]) -> dict[str, int]:
    refused = [one for one in held if one.blocked]
    by_rules = {request_of(one) for one in refused if not access_refusal(one)}
    denied = {request_of(one) for one in refused if access_refusal(one) and one.rule == DENIED_STATUS} - by_rules
    limited = {request_of(one) for one in refused if access_refusal(one)} - by_rules - denied
    return {"blocked": len(by_rules), "denied": len(denied), "limited": len(limited)}


def refused_of(matches: Mapping[str, list[DetectionRecord]]) -> dict[str, dict[str, int]]:
    return {marker: refusals_in(matched) for marker, matched in matches.items()}


def action_detail(at: datetime, given: Mapping[str, Any]) -> dict:
    shown = {key: given[key] for key in ACTION_DETAIL if given.get(key)}
    if "path" in shown:
        shown["path"] = readable_path(str(shown["path"]))
    return {"at": when(at), **shown}


def with_query(meta: Mapping[str, Any]) -> dict:
    path, query = meta.get("path"), meta.get("query")
    if not path or not query:
        return dict(meta)
    return {**meta, "path": path + ("&" if "?" in path else "?") + urlencode(dict(query))}


def target_names(found: Round) -> tuple[str, ...]:
    return tuple(name for name in (found.snapshot.get("wargame") or {}).get("hosts") or () if name)


def command_lines(found: Round) -> list[dict]:
    events = sorted(log.every(found.pk, BOTH_SIDES, frozenset({COMMAND_RUN})), key=lambda one: fired_at(one, None))
    lines: list[dict] = []
    by_mark: dict[tuple[str, str], dict] = {}
    for event in events:
        body, at = event["body"], fired_at(event, None)
        session = str(body.get("session") or "")
        mark = str(body.get("line") or "")
        held = by_mark.get((session, mark)) if mark else next(
            (line for line in reversed(lines) if line["session"] == session and not line["mark"]
             and at - line["last"] <= TYPED_TOGETHER), None)
        if held is None:
            held = {"at": at, "last": at, "session": session, "mark": mark, "typed": str(body.get("typed") or ""),
                    "whole": "", "parts": []}
            lines.append(held)
            if mark:
                by_mark[(session, mark)] = held
        held["parts"].append(str(body["command"]))
        held["whole"] = str(body.get("whole") or "") or held["whole"]
        held["last"] = max(held["last"], at)
    names = target_names(found)
    return [shown_line(line, names) for line in lines]


def shown_line(line: dict, names: Sequence[str]) -> dict:
    reaching = [part for part in line["parts"] if shell.tool_of(part, names)]
    shown = line["typed"] or shell.as_typed(line["whole"] or (line["parts"][0] if len(line["parts"]) == 1
                                                         else reaching[0] if reaching else "; ".join(line["parts"])))
    line["command"], line["command_rest"] = first_commands(shown)
    line["tool"] = shell.tool_of(line["typed"] or line["whole"], names) if line["typed"] or line["whole"] else None
    line["tool"] = line["tool"] or next((shell.tool_of(part, names) for part in reaching), None)
    return line


def first_commands(shown: str) -> tuple[str, int]:
    commands = shell.shell_commands(shown)
    if len(commands) <= COMMANDS_SHOWN:
        return shown, 0
    return shown[:commands[COMMANDS_SHOWN - 1][1]], len(commands) - COMMANDS_SHOWN


def opens_a_burst(ran_at: datetime, ordered: Sequence[ActionRecord]) -> bool:
    for place, request in enumerate(ordered):
        if request.sent_at < ran_at - COMMAND_CLOCK_SKEW:
            continue
        if request.sent_at > ran_at + COMMAND_CLOCK_SKEW:
            return False
        return place == 0 or request.sent_at - ordered[place - 1].sent_at > COMMAND_QUIET
    return False


def sent_by_lines(lines: Sequence[dict], requests: Sequence[ActionRecord]) -> dict[str, int]:
    ordered = sorted(requests, key=lambda one: one.sent_at)
    sent = sent_in_turn([(index, line) for index, line in enumerate(lines) if line["tool"]], ordered)
    left = [one for one in ordered if one.marker not in sent]
    openers = [(index, line) for index, line in enumerate(lines) if not line["tool"] and opens_a_burst(line["at"], left)]
    return {**sent, **sent_in_turn(openers, left)}


def sent_in_turn(reaching: Sequence[tuple[int, dict]], ordered: Sequence[ActionRecord]) -> dict[str, int]:
    sent: dict[str, int] = {}
    for place, (index, line) in enumerate(reaching):
        ran_at, ran_until = line["at"], line.get("last") or line["at"]
        until = reaching[place + 1][1]["at"] - COMMAND_CLOCK_SKEW if place + 1 < len(reaching) else None
        last: datetime | None = None
        for request in ordered:
            if request.marker in sent or request.sent_at < ran_at - COMMAND_CLOCK_SKEW:
                continue
            quiet_after = (max(last, ran_until) + COMMAND_QUIET if last is not None
                           else max(ran_at + COMMAND_STARTUP, ran_until + COMMAND_QUIET))
            if (until is not None and request.sent_at >= until) or request.sent_at > quiet_after:
                break
            sent[request.marker] = index
            last = request.sent_at
    return sent


def request_detail(request: ActionRecord) -> dict:
    return action_detail(request.sent_at, {"method": request.method, "path": request.path,
                                              "status": request.status})


def logged_detail(request: edge_log.OriginRequest) -> dict:
    return action_detail(request.sent, {"method": request.method, "path": request.path,
                                           "status": request.status or None})


def alerts_on(markers: Sequence[str], matches: Mapping[str, Sequence[DetectionRecord]]) -> tuple[int, dict[str, int]]:
    held = [one for marker in markers for one in matches.get(marker, ())]
    return alerted_requests(held), refusals_in(held)


def with_requests(row: dict, details: Sequence[dict]) -> dict:
    shown = list(details[:ACTIONS_SHOWN])
    return {**row, "count": len(details), "actions": shown, "rest": len(details) - len(shown)}


def action_sent(action: Action, marked: Mapping[str, Sequence[edge_log.OriginRequest]]) -> tuple[SentRequest, ...]:
    logged = marked.get(action.marker or "", ()) if action.marker else ()
    if logged:
        return tuple(sent_request(one, action.marker) for one in logged)
    return (SentRequest(key=f"action:{action.pk}", ip=action.source_ip, started=action.started,
                        ended=action.ended or action.started, marker=action.marker or None),)


def sent_request(request: edge_log.OriginRequest, marker: str | None) -> SentRequest:
    return SentRequest(key=request.id, ip=request.ip, started=request.sent, ended=request.logged_order,
                       path=request.path, marker=marker)


def case_requests(action: Action, marked: Mapping[str, Sequence[edge_log.OriginRequest]]) -> list[dict]:
    logged = sorted(marked.get(action.marker or "", ()), key=lambda one: one.logged_order)
    if logged:
        return [logged_detail(one) for one in logged]
    asked = action.meta.get("request") if isinstance(action.meta.get("request"), Mapping) else None
    if not asked or not asked.get("path"):
        return []
    query = asked.get("params") if isinstance(asked.get("params"), Mapping) else None
    given = with_query({"method": asked.get("method"), "path": asked["path"], "query": query,
                        "status": action.meta.get("status")})
    return [action_detail(action.started, given)]


def command_rows(lines: Sequence[dict], requests: Sequence[ActionRecord], sent: Mapping[str, int],
                 matches: Mapping[str, Sequence[DetectionRecord]]) -> list[dict]:
    by_line: dict[int, list[ActionRecord]] = defaultdict(list)
    for request in sorted(requests, key=lambda one: one.logged_order):
        if request.marker in sent:
            by_line[sent[request.marker]].append(request)
    rows = []
    for index, line in enumerate(lines):
        row = {"lane": ATTACK, "kind": COMMAND_RUN, "at": when(line["at"]), "command": line["command"],
               "session": line["session"] or None,
               **({"command_rest": line["command_rest"]} if line.get("command_rest") else {})}
        went = by_line.get(index)
        if went:
            alerts, refusals = alerts_on([one.marker for one in went], matches)
            row = with_requests({**row, "tool": line["tool"] or shell.program_of(line["command"]),
                                 "origin": went[0].source_ip, **origins_of(went), "alerted_requests": alerts,
                                 **refusals, SENT: tuple(one.as_sent() for one in went)},
                                [request_detail(one) for one in went])
        rows.append(row)
    return rows


def origins_of(went: Sequence[ActionRecord]) -> dict:
    sent_from = Counter(one.source_ip or "" for one in went)
    if len(sent_from) < 2:
        return {}
    return {"origins": [{"ip": ip or None, "count": sent} for ip, sent in sent_from.items()]}


def action_rows(found: Round, free_alerts: dict[str, int], alerted: dict[str, int],
                requests: Sequence[ActionRecord],
                refused: dict[str, dict[str, int]] | None = None, sent_by: Mapping[str, int] | None = None,
                matches: Mapping[str, Sequence[DetectionRecord]] | None = None,
                marked: Mapping[str, Sequence[edge_log.OriginRequest]] | None = None) -> list[dict]:
    rows, free = [], defaultdict(list)
    run_actions = set(ToolRun.objects.filter(action__round=found, action__case_id=None)
                      .values_list("action_id", flat=True))
    for action in Action.objects.filter(round=found).order_by("started", "id"):
        if action.pk in run_actions:
            continue
        if action.case_id:
            rows.append(with_requests(
                {"lane": ATTACK, "kind": "case", "at": when(action.started), "case": action.case_id,
                 "tool": action.meta.get("tool"), "origin": action.source_ip,
                 "alerted_requests": alerted.get(action.marker, 0), **refusals_in(()),
                 **(refused or {}).get(action.marker, {}), SENT: action_sent(action, marked or {})},
                case_requests(action, marked or {})))
        else:
            free[(action.source_ip or "", via_of(action))].append((action.started, action.ended,
                                                                    with_query(action.meta), action.marker,
                                                                    action.started,
                                                                    action_sent(action, {})))
    for request in sorted(requests, key=lambda record: record.logged_order):
        if request.marker in (sent_by or {}):
            continue
        free[(request.source_ip or "", None)].append((request.sent_at, request.ended_at,
                                              {"method": request.method, "path": request.path,
                                               "status": request.status}, request.marker, request.logged_order,
                                              (request.as_sent(),)))
    for (origin, via), actions in sorted(free.items(), key=lambda pair: min(action[0] for action in pair[1])):
        actions.sort(key=lambda action: action[4])
        alerts = (alerts_on([action[3] for action in actions if action[3]], matches)[0] if matches is not None
                  else free_alerts.get(origin, 0))
        rows.append(with_requests(
            {"lane": ATTACK, "kind": "free_actions", "at": when(actions[0][0]), "origin": origin or None,
             "until": when(max(action[1] or action[0] for action in actions)), "alerted_requests": alerts,
             **refusals_in(()), **({"via": via} if via else {}),
             SENT: tuple(one for action in actions for one in action[5])},
            [action_detail(at, given) for at, _, given, _, _, _ in actions]))
    return rows


def via_of(action: Action) -> str | None:
    return SITE_PANE if action.kind == SITE_PANE else None


def taking_row(timeline: Sequence[dict], held: Mapping[str, Any]) -> dict | None:
    return next((row for row in timeline if all(row.get(key) == value for key, value in held.items())), None)


def marker_rows(found: Round, requests: Sequence[ActionRecord],
                sent_by: Mapping[str, int] | None = None,
                lines: Sequence[dict] = ()) -> dict[str, dict[str, Any]]:
    held: dict[str, dict[str, Any]] = {}
    for action in Action.objects.filter(round=found).exclude(marker=None):
        held[action.marker] = ({"kind": "case", "case": action.case_id, "origin": action.source_ip,
                                "at": when(action.started)} if action.case_id
                               else {"kind": "free_actions", "origin": action.source_ip or None,
                                     "via": via_of(action)})
    for request in requests:
        index = (sent_by or {}).get(request.marker)
        held.setdefault(request.marker, {"kind": COMMAND_RUN, "at": when(lines[index]["at"]),
                                         "session": lines[index]["session"] or None} if index is not None
                        else {"kind": "free_actions", "origin": request.source_ip or None, "via": None})
    return held


def submissions(found: Round) -> dict[str, datetime]:
    if not losses.takes_loot(found):
        return {}
    taken = losses.loot_keys(found)
    return {key: lost.submitted_at or lost.achieved_at for key, lost in losses.losses(found).items()
            if not lost.penalty and key in taken}


def submission_rows(submitted: Mapping[str, datetime]) -> list[dict]:
    return [{"lane": ATTACK, "kind": LOOT_SUBMITTED, "at": when(at)} for at in sorted(set(submitted.values()))]


def with_taking_rows(timeline: Sequence[dict], markers: Mapping[str, Mapping[str, Any]],
                     score: Mapping[str, Any], submitted: Mapping[str, datetime] | None = None) -> list[dict]:
    taken = {}
    for lost in score["objectives"]["lost"]:
        at = (submitted or {}).get(lost["key"])
        held = ({"kind": LOOT_SUBMITTED, "at": when(at)} if at is not None
                else markers.get(lost.get("attributed_marker") or ""))
        row = taking_row(timeline, held) if held else None
        if row is not None:
            taken[lost["key"]] = row_id(row)
    lost_rows = [row for row in timeline if row.get("key") in taken and row.get("lane") in LOST_LANES]
    together: dict[str, list[dict]] = defaultdict(list)
    for row in lost_rows:
        together[taken[row["key"]]].append({"key": row["key"], "name": row.get("name")})
    named, shown = set(), []
    for row in timeline:
        action = taken.get(row.get("key")) if row.get("lane") in LOST_LANES else None
        if action is not None and action not in named:
            named.add(action)
            row = {**row, "taken_by": action, "taken_with": together[action]}
        shown.append(row)
    return shown


def free_alerts_of(score: dict) -> dict[str, int]:
    return {origin["ip"]: origin["alerted_requests"] for origin in score["free_actions"]["by_origin"]}


def alert_group(detection: DetectionRecord, owners: frozenset[str], line: str | None = None) -> tuple:
    owner = line or (detection.marker if detection.marker in owners else None)
    if access_refusal(detection):
        return owner, detection.engine, detection.rule
    if owner or detection.engine == ENGINE_WAF:
        return owner, detection.engine, None
    return owner, detection.engine, detection.rule or detection.signature


def rules_per_request(seen: Sequence[DetectionRecord]) -> dict[tuple, frozenset[str]]:
    matched: dict[tuple, set[str]] = defaultdict(set)
    for detection in seen:
        if detection.engine == ENGINE_WAF and not access_refusal(detection):
            matched[request_of(detection)].add(detection.rule or detection.signature)
    return {request: frozenset(rules) for request, rules in matched.items()}


def refuses(detection: DetectionRecord, at: datetime, refusing: Mapping[datetime, bool],
            access: Mapping[datetime, tuple[frozenset[str], bool]]) -> bool:
    if not access_refusal(detection):
        return refusing.get(at, False)
    denied, limited = access.get(at, (frozenset(), False))
    return detection.src_ip in denied if detection.rule == DENIED_STATUS else limited


def refusal_span(detection: DetectionRecord, times: Sequence[datetime], refusing: Mapping[datetime, bool],
                 access: Mapping[datetime, tuple[frozenset[str], bool]]) -> int:
    span = bisect_right(times, detection.timestamp)
    if span > 0 and refuses(detection, times[span - 1], refusing, access):
        return span
    logged_second_ends = detection.timestamp.replace(microsecond=0) + LOGGED_TO_THE_SECOND
    for later in range(span, len(times)):
        if access_refusal(detection) and times[later] >= logged_second_ends:
            break
        if refuses(detection, times[later], refusing, access):
            return later + 1
    return span


def request_spans(seen: Sequence[DetectionRecord], went_live: Mapping[str, Sequence[datetime]],
                  refusing: Mapping[datetime, bool],
                  access: Mapping[datetime, tuple[frozenset[str], bool]]) -> dict[tuple, int]:
    spans: dict[tuple, int] = {}
    for detection in sorted((one for one in seen if one.blocked and one.engine == ENGINE_WAF),
                            key=lambda one: not access_refusal(one)):
        spans.setdefault(request_of(detection),
                         refusal_span(detection, went_live.get(ENGINE_WAF, []), refusing, access))
    return spans


def matched_rules(held: Sequence[DetectionRecord]) -> list[dict]:
    named: dict[str, str] = {}
    for one in sorted(held, key=lambda one: one.timestamp):
        named.setdefault(one.rule or one.signature, one.signature)
    times = Counter(one.rule or one.signature for one in held)
    ranked = sorted(named.items(), key=lambda pair: (-times[pair[0]], pair[0]))
    return [{"rule": rule, "signature": signature, "count": times[rule]} for rule, signature in ranked[:MATCHED_SHOWN]]


def alert_rows(seen: Sequence[DetectionRecord], owners: frozenset[str] = frozenset(),
               applied: dict[str, Sequence[datetime]] | None = None,
               refusing: Mapping[datetime, bool] | None = None,
               access: Mapping[datetime, tuple[frozenset[str], bool]] | None = None,
               lines: Mapping[str, str] | None = None,
               sent_owners: Mapping[str, str] | None = None) -> list[dict]:
    went_live = {engine: sorted(times) for engine, times in (applied or {}).items()}
    grouped: dict[tuple, list[DetectionRecord]] = defaultdict(list)
    matched = rules_per_request(seen)
    refused_by_request: dict[tuple, list[DetectionRecord]] = defaultdict(list)
    for one in seen:
        if one.blocked:
            refused_by_request[request_of(one)].append(one)
    spans = request_spans(seen, went_live, refusing or {}, access or {})
    for detection in seen:
        if access_refusal(detection) and request_of(detection) in matched:
            continue
        span = spans.get(request_of(detection)) if detection.engine == ENGINE_WAF else None
        if span is None:
            span = bisect_right(went_live.get(detection.engine, []), detection.timestamp)
        line = (lines or {}).get(detection.detection_id)
        span = 0 if line else span
        grouped[(*alert_group(detection, owners, line), span, detection.src_ip or None, line)].append(detection)
    rows = []
    for (_, engine, _, span, origin, line), held in grouped.items():
        first = min(held, key=lambda one: one.timestamp)
        rules = Counter((one.rule, one.signature) for one in held)
        rule, signature = max(rules, key=rules.__getitem__)
        named = {one.rule or one.signature for one in held}
        at = max(first.timestamp, went_live[engine][span - 1]) if span else first.timestamp
        row = {"lane": DEFENCE, "kind": "alerts", "at": when(at), "engine": engine, "origin": origin,
                     "rule": rule, "signature": signature, "count": len(held),
                     "requests": (alerted_on(held, sent_owners or {}) if engine == ENGINE_IDS
                                  else len({waf_entry(one) for one in held})),
                     **refusals_in(one for request in {request_of(mine) for mine in held}
                                   for one in refused_by_request.get(request, ())),
                     "rules": len(named), "matched": matched_rules(held),
                     "other_rules": max(0, len(named) - MATCHED_SHOWN),
                     "until": when(max(one.timestamp for one in held)), **({"for_row": line} if line else {})}
        rows.append(with_refused_requests(held, row))
    return rows


def alerted_on(held: Sequence[DetectionRecord], owners: Mapping[str, str]) -> int:
    unowned = [one for one in held if one.detection_id not in owners]
    return len({owners[one.detection_id] for one in held if one.detection_id in owners}) + alerted_requests(unowned)


def refused_request_detail(detection: DetectionRecord) -> dict:
    said = detection.signature.split(" ")
    return action_detail(detection.timestamp, {"method": said[1] if len(said) > 2 else None,
                                               "path": detection.uri or (said[2] if len(said) > 2 else None),
                                               "status": int(detection.rule)})


def with_refused_requests(held: Sequence[DetectionRecord], row: dict) -> dict:
    if not all(access_refusal(one) for one in held):
        return row
    details = [refused_request_detail(one) for one in sorted(held, key=lambda one: one.timestamp)]
    shown = details[:ACTIONS_SHOWN]
    return {**row, "actions": shown, "rest": len(details) - len(shown)}


def with_request_cells(rows: Sequence[dict], seen: Sequence[DetectionRecord]) -> tuple[dict[str, str],
                                                                                     dict[str, str]]:
    sending = [(row, row.pop(SENT)) for row in rows if SENT in row]
    owners = sent_to([one for _, sent in sending for one in sent], seen)
    by_key: dict[str, list[DetectionRecord]] = defaultdict(list)
    for detection in seen:
        if detection.detection_id in owners:
            by_key[owners[detection.detection_id]].append(detection)
    row_of: dict[str, str] = {}
    for row, sent in sending:
        keys = [one.key for one in sent]
        cells = request_cells(keys, owners, (one for key in set(keys) for one in by_key.get(key, ())))
        row.update({key: value for key, value in cells.shown().items() if key != "count"})
        row_of.update((key, row_id(row)) for key in keys)
    return {detection: row_of[key] for detection, key in owners.items() if key in row_of}, owners


def live_at(found: Round) -> dict[tuple[str, int], datetime]:
    return {(held.engine, held.version): held.took_effect for held in RuleSet.objects.filter(round=found)}


def in_round_from(found: Round) -> dict[tuple[str, int], datetime]:
    return {(held.engine, held.version): held.in_round_from
            for held in RuleSet.objects.filter(round=found).select_related("round")}


def denies_seen(events: Sequence[dict]) -> dict[str, datetime]:
    seen: dict[str, datetime] = {}
    for event in events:
        if event["kind"] == "origin.spent" and event["body"].get("by") == "deny" and event["body"].get("spent_at"):
            at = datetime.fromisoformat(event["body"]["spent_at"])
            seen[event["body"]["ip"]] = min(at, seen.get(event["body"]["ip"], at))
    return seen


def live_by_its_denies(found: Round, live: Mapping[tuple[str, int], datetime],
                       events: Sequence[dict]) -> dict[tuple[str, int], datetime]:
    refused = denies_seen(events)
    if not refused:
        return dict(live)
    waf = configured().waf
    held = dict(live)
    before: datetime | None = None
    denying: frozenset[str] = frozenset()
    for rule_set in RuleSet.objects.filter(round=found, engine=ENGINE_WAF).order_by("version"):
        key = (ENGINE_WAF, rule_set.version)
        denied = frozenset(crs.denied_addresses(rule_set.files, sorted(refused), waf))
        earliest = [refused[ip] for ip in denied - denying if before is None or refused[ip] > before]
        if key in held and earliest:
            held[key] = min(held[key], min(earliest))
        before, denying = held.get(key, before), denied
    return held


def waf_refusing(found: Round) -> dict[datetime, bool]:
    waf = configured().waf
    return {held.took_effect: crs.rule_engine(held.files, waf) == crs.ENGINE_MODES["on"]
            for held in RuleSet.objects.filter(round=found, engine=ENGINE_WAF)}


def waf_access(found: Round, seen: Sequence[DetectionRecord]) -> dict[datetime, tuple[frozenset[str], bool]]:
    waf = configured().waf
    addresses = sorted({one.src_ip for one in seen if access_refusal(one) and one.src_ip})
    held = {}
    for rule_set in RuleSet.objects.filter(round=found, engine=ENGINE_WAF):
        zones = crs.limit_zones_in("\n".join(crs.nginx_texts(rule_set.files, waf)))
        held[rule_set.took_effect] = (frozenset(crs.denied_addresses(rule_set.files, addresses, waf)),
                                      bool(zones.rates or zones.shared))
    return held


def applied_by_engine(found: Round) -> dict[str, list[datetime]]:
    applied: dict[str, list[datetime]] = defaultdict(list)
    for (engine, _), took_effect in live_at(found).items():
        applied[engine].append(took_effect)
    return dict(applied)


def fired_at(event: dict, end: datetime | None, live: dict[tuple[str, int], datetime] | None = None) -> datetime:
    if event["kind"] == "origin.spent" and event["body"].get("spent_at"):
        return datetime.fromisoformat(event["body"]["spent_at"])
    if event["kind"] == "command.run" and event["body"].get("ran_at"):
        return datetime.fromisoformat(event["body"]["ran_at"])
    if event["kind"] == "commands.stopped":
        return datetime.fromisoformat(event["body"]["since"])
    at = event["at"]
    if event["kind"] == "rule.applied":
        at = (live or {}).get((event["body"].get("engine"), event["body"].get("version")), at)
    return min(at, end) if end else at


def denies_by_version(found: Round) -> dict[int, list[str]]:
    addresses = sorted(set(Origin.objects.filter(round=found).values_list("ip", flat=True)))
    if not addresses:
        return {}
    waf = configured().waf
    held: dict[int, list[str]] = {}
    before: frozenset[str] = frozenset()
    for rule_set in RuleSet.objects.filter(round=found, engine=ENGINE_WAF).order_by("version"):
        denied = frozenset(crs.denied_addresses(rule_set.files, addresses, waf))
        if denied - before:
            held[rule_set.version] = sorted(denied - before)
        before = denied
    return held


def tool_runs(found: Round, events: Sequence[dict]) -> dict[int, dict]:
    asked = {event["body"]["run"] for event in events if event["kind"] in TOOL_KINDS}
    return {run.pk: {"tool": run.tool, **({"case": run.action.case_id} if run.action.case_id else {})}
            for run in ToolRun.objects.filter(pk__in=asked, action__round=found).select_related("action")}


def run_requests(found: Round, marked: Mapping[str, Sequence[edge_log.OriginRequest]],
                 matches: Mapping[str, Sequence[DetectionRecord]]) -> dict[int, dict]:
    held = {}
    for run in ToolRun.objects.filter(action__round=found, action__case_id=None).select_related("action"):
        marker = run.action.marker or ""
        logged = sorted(marked.get(marker, ()), key=lambda one: one.logged_order)
        alerts, refusals = alerts_on([marker], matches)
        held[run.pk] = with_requests({"origin": run.action.source_ip, "alerted_requests": alerts, **refusals,
                                      SENT: tuple(sent_request(one, marker) for one in logged)},
                                     [logged_detail(one) for one in logged])
    return held


def event_rows(found: Round, marked: Mapping[str, Sequence[edge_log.OriginRequest]] | None = None,
               matches: Mapping[str, Sequence[DetectionRecord]] | None = None) -> list[dict]:
    end = found.ended or found.ends_at
    rows = []
    events = [event for event in events_of(found) if event["kind"] != COMMAND_RUN]
    live = live_by_its_denies(found, in_round_from(found), events)
    runs = tool_runs(found, events)
    sent = run_requests(found, marked or {}, matches or {})
    denies = denies_by_version(found)
    forced = any(event["kind"] == ORIGIN_SWITCHED and event["body"].get("by") in REFUSED_BY for event in events)
    fell = {key: lost for key, lost in losses.losses(found).items() if not lost.penalty}
    for event in events:
        lane = ATTACK if event["kind"] in ATTACK_KINDS else DEFENCE if event["kind"] in DEFENCE_KINDS else None
        if event["kind"] in SHARED_KINDS or event["kind"] == ROUND_END:
            lane = DEFENCE if event["body"].get("penalty") else BOTH
        if event["kind"] == ORIGIN_SWITCHED and event["body"].get("by") in REFUSED_BY:
            lane = BOTH
        if event["kind"] == ORIGIN_SPENT and event["body"].get("by") in REFUSED_BY and not forced:
            lane = BOTH
        if lane is None:
            continue
        at = fired_at(event, end, live)
        lost = fell.get(event["body"].get("key")) if event["kind"] == losses.LOST_KIND else None
        if lost is not None:
            at = min(lost.achieved_at, end) if end else lost.achieved_at
        named = runs.get(event["body"]["run"], {}) if event["kind"] in TOOL_KINDS else {}
        if lost is not None and lost.timed_by:
            named = {"timed_by": lost.timed_by}
        if event["kind"] == TOOL_STARTED and named.get("case"):
            continue
        if event["kind"] == TOOL_STARTED:
            named = {**named, **sent.get(event["body"]["run"], {})}
        if event["kind"] == "rule.applied" and event["body"].get("engine") == ENGINE_WAF:
            named = {**named, **({"denies": denies[event["body"]["version"]]}
                                 if event["body"].get("version") in denies else {})}
        body = {**event["body"], "reason": found.end_reason} if event["kind"] == ROUND_END and found.end_reason \
            else event["body"]
        rows.append({"lane": lane, "kind": event["kind"], "at": when(at), **named, **body})
    return rows


def in_order(row: dict) -> tuple:
    at = notes.written_at(row.get("at"))
    if at is None:
        return (0, None, 0, None)
    rank = 2 if row.get("kind") == ROUND_END else 0 if row.get("kind") in CAUSES else 1
    return (1, at.replace(microsecond=0), rank, at)


def note_rows(found: Round) -> list[dict]:
    rows = [{"lane": note.run.player.side, "kind": "bot_note", "at": when(note.at), "note": note.kind,
             "text": notes.shown_note(note.kind, note.text, note.at), "closing": note.run.closing.strip()}
            for note in bot_runs.notes_of(found) if not notes.intent_note(note.text)]
    return [{key: value for key, value in row.items() if key != "closing"} for row in rows
            if row["text"] and row["text"] != notes.shown_closing(row["closing"])]


def row_id(row: Mapping[str, Any]) -> str:
    named = {key: row[key] for key in ROW_ID_KEYS if row.get(key) is not None}
    return hashlib.sha1(json.dumps(named, sort_keys=True, default=str).encode()).hexdigest()[:ROW_ID_LENGTH]


def to_the_rows(composed: dict[str, Any]) -> dict[str, Any]:
    rows = [row for row in composed.get("timeline") or [] if row.get("kind") != "bot_note"]
    words, clocks = notes.row_words(rows), notes.row_clocks(rows)
    timeline = []
    for row in composed.get("timeline") or []:
        if row.get("kind") != "bot_note":
            timeline.append(row)
        elif text := notes.kept_to_the_rows(str(row.get("text") or ""), words, clocks):
            timeline.append({**row, "text": text})
    return {**composed, "timeline": [{**row, "id": row.get("id") or row_id(row)} for row in timeline]}


def error_lines(run) -> list[str]:
    said = run.notes.filter(kind=bot_runs.ERROR_NOTE).order_by("at", "id").values_list("text", flat=True)
    return list(dict.fromkeys(said))


def bot_lines(found: Round) -> list[dict]:
    lines, now = [], timezone.now()
    for run in bot_runs.runs_of(found):
        line = {"side": run.player.side, "step": run.player.step, "model": run.model, "status": run.status,
                "exit": run.exit, "cost_usd": run.cost_usd, "turns": run.turns, "refusals": run.refusals,
                "writing": bot_runs.writing(run, now), "finished": when(run.finished),
                "left_of_round_s": bot_runs.left_of_round(run, found)}
        lines.append({**line, "errors": error_lines(run)} if run.status == bot_runs.FAILED else line)
    return lines


def objective_marks(score: dict) -> list[dict]:
    return [{"key": one["key"], "name": one["name"], "detected": one["detected"], "penalty": one["penalty"],
             "first_action_at": one.get("first_action_at"), "fell_at": one.get("fell_at"),
             "timed_by": one.get("timed_by")}
            for one in score["objectives"]["lost"]]


def marked_of(found: Round) -> dict[str, tuple]:
    try:
        return edge_log.marked_requests(found)
    except errors.Unavailable:
        return {}


def compose(found: Round, acted: Sequence[ActionRecord], seen: Sequence[DetectionRecord], score: dict[str, Any],
            pending: bool) -> dict[str, Any]:
    matches = scored_matches(found, acted, seen)
    alerted, refused, marked = alerts_of(matches), refused_of(matches), marked_of(found)
    requests = [one for one in acted if one.kind == ACTION_ORIGIN_REQUEST]
    titles = content.case_titles(found.snapshot)
    owners = frozenset(one.marker for one in acted if one.kind != ACTION_ORIGIN_REQUEST and one.marker)
    lines = command_lines(found)
    sent_by = sent_by_lines(lines, requests)
    submitted = submissions(found)
    line_rows = command_rows(lines, requests, sent_by, matches)
    acted_rows = action_rows(found, free_alerts_of(score), alerted, requests, refused, sent_by, matches, marked)
    happened = event_rows(found, marked, matches)
    owned, sent_owners = with_request_cells([*acted_rows, *line_rows, *happened], seen)
    timeline = (acted_rows + line_rows + submission_rows(submitted)
                + alert_rows(seen, owners, applied_by_engine(found), waf_refusing(found), waf_access(found, seen),
                             owned, sent_owners)
                + happened + note_rows(found))
    timeline = [{**row, "title": titles.get(row["case"], row["case"])} if row.get("case") else row for row in timeline]
    timeline.sort(key=in_order)
    timeline = with_taking_rows(timeline, marker_rows(found, requests, sent_by, lines), score, submitted)
    return to_the_rows({
        "round": found.pk, "matchup": found.matchup, "pending": pending,
        "steps": {player.side: player.step for player in Player.objects.filter(round=found) if player.step},
        "bots": bot_lines(found), "objectives": objective_marks(score),
        "timeline": timeline, "score": {"pending": pending, **score},
    })
