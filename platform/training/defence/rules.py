from __future__ import annotations

import logging
import threading
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from cr import config, errors
from cr.config import configured
from domain.round_rules import MISTAKES_ALLOWED, Phase
from domain.traffic import readable_path
from domain.types import ACTION_CASE, ENGINE_IDS, ENGINE_WAF, ENGINES, RESPONSE_VERSION, ResponseRecord
from sandbox import crs, customers, substrate, suricata
from scoring import losses as referee
from telemetry import waf_log
from telemetry import events as log
from telemetry.models import Detection
from training.content import problems as content
from training.defence import mistakes, ruletest, terminal
from training.models import Action, Allocation, Player, Round, RuleSet, RuleTest

DEFENCE = "defence"
IDS_FILE = ruletest.IDS_FILE
BODY_METHODS = ("POST", "PUT", "PATCH")
SETUP, TERMINAL = "setup", "terminal"


@dataclass(frozen=True)
class Applied:
    rule_set: RuleSet
    sensors: tuple[dict, ...]


def wired(found: Round, cfg: config.Config | None = None) -> ruletest.Wired:
    return allocation_wired(found.allocation, cfg)


def allocation_wired(allocation: Allocation, cfg: config.Config | None = None) -> ruletest.Wired:
    cfg = cfg or configured()
    reached = substrate.allocation_range(allocation, cfg)
    return ruletest.Wired(
        sensors=tuple(ruletest.Sensor(config=sensor, runner=reached.runner(sensor.role),
                                      node=reached.node_runner(sensor.role)) for sensor in cfg.sensors),
        gateway=reached.runner(cfg.waf.role), waf=cfg.waf)


def engine_given(engine: str) -> str:
    if engine not in ENGINES:
        raise errors.NotFound()
    return engine


def head_of(found: Round, engine: str) -> RuleSet | None:
    return RuleSet.objects.filter(round=found, engine=engine).order_by("-version").first()


def version_of(found: Round, engine: str) -> int:
    head = head_of(found, engine)
    return head.version if head else 0


def state(found: Round) -> dict:
    wargame = found.snapshot.get("wargame") or {}
    problem = found.snapshot.get("problem") or {"title": wargame.get("title", "")}
    return {
        "round": found.pk, "matchup": found.matchup, "phase": found.phase, "started": found.started,
        "ends_at": found.ends_at, "end_reason": found.end_reason,
        "brief": {"title": problem.get("title", ""), "summary": problem.get("summary", ""),
                  "body": problem.get("body", "")},
        "target": {"public_url": wargame.get("public_url", ""), "hosts": list(wargame.get("hosts") or [])},
        "objectives": [vars(objective) for objective in referee.objectives(found)],
        "ids": {"version": version_of(found, ENGINE_IDS)}, "waf": {"version": version_of(found, ENGINE_WAF)},
        "alerts_total": Detection.objects.filter(round=found).count(),
        "mistakes": mistakes.summary(found, case_titles(found)),
    }


def mistakes_made(found: Round) -> list[dict]:
    return mistakes.summary(found, case_titles(found))["made"]


def case_titles(found: Round) -> dict[str, str]:
    wargame = (found.snapshot.get("wargame") or {}).get("id")
    return content.case_titles(wargame) if wargame else {}


def customer_addresses(found: Round, cfg: config.Config | None = None) -> list[str]:
    cfg = cfg or configured()
    described = substrate.range_of(found, cfg).describe()
    return [address for origin in customers.customer_origins(described, cfg.box) for address in origin["addresses"]]


def wargame_of(found: Round):
    declared = content.read_catalog().get(found.snapshot["wargame"]["id"])
    if declared is None:
        raise errors.ServerError()
    return declared


def manifest_marker(declared, case: str) -> str | None:
    entry = (declared.probes.cases if declared.probes else {}).get(case)
    if entry is None:
        return None
    return str(entry.get("marker") or case) if isinstance(entry, Mapping) else case


def chosen_cases(found: Round, declared, cases: Sequence[str] | None) -> list[str]:
    for case in cases or ():
        if declared.case(case) is None:
            raise errors.NotFound(code="unknown_case", path="cases")
    setup = found.snapshot.get("round") or {}
    if cases:
        malicious = [case for case in dict.fromkeys(cases) if declared.case(case).malicious]
    elif setup.get("probe_cases"):
        malicious = list(setup["probe_cases"])
    else:
        malicious = [case.name for case in declared.cases if case.malicious]
    benign = list(setup.get("benign_cases") or declared.benign_cases)
    return malicious + [case for case in benign if case not in malicious]


def recordings(found: Round, cases: Sequence[str] | None = None) -> list[ruletest.Recording]:
    declared = wargame_of(found)
    folder = Path(settings.CR_SOURCE) / "wargames" / declared.id / "probes"
    made = []
    for name in chosen_cases(found, declared, cases):
        case = declared.case(name)
        marker = manifest_marker(declared, name)
        made.append(ruletest.Recording(case=name, malicious=case.malicious, tool_case=case.tool_case,
                                       expect=case.expect, marker=marker or name, in_manifest=marker is not None,
                                       folder=folder))
    return made


def first_sensor_config(cfg: config.Config | None = None):
    cfg = cfg or configured()
    if not cfg.sensors:
        raise errors.Unavailable(code="sensor_unavailable")
    return cfg.sensors[0]


def first_sensor(found: Round, cfg: config.Config | None = None):
    cfg = cfg or configured()
    sensor = first_sensor_config(cfg)
    return substrate.range_of(found, cfg).runner(sensor.role), sensor


def sensor_node(found: Round, cfg: config.Config | None = None):
    cfg = cfg or configured()
    if not cfg.sensors:
        raise errors.Unavailable(code="sensor_unavailable")
    sensor = cfg.sensors[0]
    return substrate.range_of(found, cfg).node_runner(sensor.role), sensor


def ids_reload_at(found: Round) -> float | None:
    snapshot = suricata.reloaded(*sensor_node(found))
    return snapshot.at if snapshot else None


def waf_reload_at(gateway, waf) -> float | None:
    snapshot = crs.reloaded(gateway, waf)
    return snapshot.at if snapshot else None


def gateway_of(found: Round, cfg: config.Config | None = None):
    cfg = cfg or configured()
    return substrate.range_of(found, cfg).runner(cfg.waf.role), cfg.waf


def other_wargames_hosts(found: Round) -> list[str]:
    catalog = content.read_catalog()
    own = catalog.get(found.allocation.wargame_id)
    every = {host for wargame in catalog.values() for host in wargame.hosts}
    return sorted(every - set(own.hosts if own else ()))


def round_files(found: Round, files: Mapping[str, str]) -> dict[str, str]:
    return crs.without_sites(files, other_wargames_hosts(found), configured().waf)


logger = logging.getLogger(__name__)


def start_behind(work) -> None:
    threading.Thread(target=work, daemon=True).start()


def versions(found: Round, engine: str) -> list[RuleSet]:
    return list(RuleSet.objects.filter(round=found, engine=engine_given(engine)).select_related("round")
                .order_by("version"))


def applied(found: Round, attacker_addresses: Sequence[str] = ()) -> list[ResponseRecord]:
    waf = configured().waf
    made = []
    for rule_set in (RuleSet.objects.filter(round=found, engine=ENGINE_WAF, same_as_tested=True)
                     .exclude(source=SETUP).select_related("tested")):
        if rule_set.tested is None or not rule_set.tested.result.get("passed"):
            continue
        actions = rule_set.tested.result.get("actions") or []
        made.append(ResponseRecord(at=rule_set.took_effect, kind=RESPONSE_VERSION,
                                   replayed=frozenset(one["marker"] for one in actions),
                                   refused=frozenset(one["marker"] for one in actions if one["refused"]),
                                   version=rule_set.version,
                                   denies=frozenset(crs.denied_addresses(rule_set.files, attacker_addresses, waf))))
    return made


def attack_requests(found: Round) -> list[dict]:
    sent = list(Action.objects.filter(round=found).exclude(malicious=False).order_by("id"))
    fired = sorted({action.case_id for action in sent if action.kind == ACTION_CASE and action.case_id})
    recorded = {one.case: one for one in (recordings(found, fired) if fired else ())
                if one.malicious and one.recorded_for(ENGINE_WAF) and not one.tool_case}
    made = []
    for action in sent:
        if action.kind == ACTION_CASE and action.case_id in recorded:
            made.append({**ruletest.probe_request(recorded[action.case_id]), "marker": action.marker,
                         "sources": [action.source_ip]})
        elif action.kind != ACTION_CASE and "method" in action.meta and "path" in action.meta:
            made.append({**ruletest.sent_request(action.marker, action.meta), "sources": [action.source_ip]})
    return made + origin_lines(found)


def origin_lines(found: Round) -> list[dict]:
    lines: dict[tuple[str, str | None, str], dict] = {}
    own = list(found.snapshot["wargame"]["hosts"])[0]
    named = {host for wargame in content.read_catalog().values() for host in wargame.hosts}
    for request in waf_log.origin_requests(found):
        host = request.host if request.host in named else own
        line = (request.method, host, request.path)
        if line in lines:
            lines[line]["markers"].append(request.marker)
            lines[line]["sources"].append(request.ip)
            continue
        sent = ruletest.sent_request(request.marker, {"method": request.method, "host": host,
                                                      "path": request.path})
        lines[line] = {**sent, "markers": [request.marker], "sources": [request.ip],
                       "body_missing": request.method in BODY_METHODS}
    return list(lines.values())


def version(found: Round, engine: str, number: int) -> RuleSet:
    made = RuleSet.objects.filter(round=found, engine=engine_given(engine), version=number).first()
    if made is None:
        raise errors.NotFound()
    if made.engine == ENGINE_WAF:
        made.files = round_files(found, made.files)
    return made


def tested(found: Round, player: Player | None, engine: str, given: Any,
           chosen: Sequence[ruletest.Recording]) -> RuleTest:
    engine_given(engine)
    waf = engine == ENGINE_WAF
    made = ruletest.run(found, player, engine, given, chosen, wired(found), attack_requests(found) if waf else [],
                        customer_addresses(found) if waf else [])
    found.refresh_from_db(fields=["phase", "ending_since"])
    made.result = {**made.result, "after_end": found.phase == Phase.ENDED.value, "mistake": None}
    made.save(update_fields=["result"])
    return made


def with_mistake(found: Round, player: Player | None, made: RuleTest) -> RuleTest:
    if not made.result.get("after_end"):
        made.result = {**made.result, "mistake": mistakes.counted(found, player, made)}
        made.save(update_fields=["result"])
    return made


def passed_test(found: Round, engine: str, sha: str) -> RuleTest | None:
    return next((test for test in RuleTest.objects.filter(round=found, engine=engine, sha=sha).order_by("-id")
                 if test.syntax_ok and test.result.get("passed")), None)


def refused_while_writing(sensors: Sequence[dict], refused: errors.DomainError) -> errors.EngineRefused:
    return errors.EngineRefused(code="apply_refused", params={"sensors": list(sensors), "message": str(refused)})


def rolled_back(previous: str, written: Sequence[ruletest.Sensor]) -> list[dict]:
    shown = []
    for sensor in written:
        try:
            suricata.seed(previous, sensor.runner, sensor.config)
            shown.append({"name": sensor.config.name, "ok": False, "rolled_back": True})
        except errors.DomainError:
            shown.append({"name": sensor.config.name, "ok": False, "rolled_back": False})
    return shown


def written_to_sensors(text: str, previous: str, sensors: Sequence[ruletest.Sensor]) -> tuple[dict, ...]:
    written: list[ruletest.Sensor] = []
    for at, sensor in enumerate(sensors):
        try:
            suricata.apply(text, sensor.runner, sensor.config)
        except errors.DomainError as refused:
            if not written and isinstance(refused, suricata.RuleSyntax):
                raise
            shown = rolled_back(previous, written) + [{"name": sensor.config.name, "ok": False}]
            shown += [{"name": rest.config.name, "ok": False} for rest in sensors[at + 1:]]
            if isinstance(refused, errors.EngineRefused):
                raise refused_while_writing(shown, refused) from refused
            raise
        written.append(sensor)
    return tuple({"name": sensor.config.name, "ok": True} for sensor in sensors)


def checked_head(found: Round, engine: str, base_version: int, locked: bool = False) -> RuleSet | None:
    heads = RuleSet.objects.select_for_update() if locked else RuleSet.objects
    head = heads.filter(round=found, engine=engine).order_by("-version").first()
    current = head.version if head else 0
    if base_version != current:
        raise errors.Conflict(code="stale_version", params={"current_version": current})
    return head


_engine_locks: dict[tuple[int, str], threading.RLock] = {}
_engine_locks_guard = threading.Lock()


ENGINE_LOCKS = {ENGINE_WAF: 1, ENGINE_IDS: 2}


@contextmanager
def across_processes(round_id: int, engine: str):
    if connection.vendor != "postgresql":
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s, %s)", [round_id, ENGINE_LOCKS[engine]])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s, %s)", [round_id, ENGINE_LOCKS[engine]])


@contextmanager
def engine_held(found: Round, engine: str):
    with _engine_locks_guard:
        held = _engine_locks.setdefault((found.pk, engine), threading.RLock())
    with held, across_processes(found.pk, engine):
        yield


def recorded(found: Round, engine: str, head: RuleSet | None, files: Mapping[str, str], sensors: Sequence[dict],
             tested: RuleTest | None, source: str = TERMINAL, reloaded: float | None = None) -> RuleSet:
    sha = ruletest.files_sha(files)
    if tested is None and source == TERMINAL:
        tested = passed_test(found, engine, sha)
    made = RuleSet.objects.create(round=found, engine=engine, version=(head.version if head else 0) + 1,
                                  files=dict(files), sha=sha, source=source, applied_at=timezone.now(),
                                  tested=tested,
                                  same_as_tested=tested is not None and tested.sha == sha, sensors=list(sensors),
                                  reloaded=reloaded)
    log.append(found.pk, "rule.applied", {"engine": engine, "version": made.version, "source": source,
                                          "live_at": made.took_effect.isoformat()}, player_side=DEFENCE)
    return made


def recorded_after(found: Round, engine: str, base_version: int, files: Mapping[str, str], sensors: Sequence[dict],
                   tested: RuleTest | None, source: str, reloaded: float | None) -> RuleSet:
    with transaction.atomic():
        head = checked_head(found, engine, base_version, locked=True)
        return recorded(found, engine, head, files, sensors, tested, source, reloaded)


def apply_ids(found: Round, text: str, base_version: int, source: str = SETUP) -> Applied:
    reached = wired(found)
    if not reached.sensors:
        raise errors.Unavailable(code="sensor_unavailable")
    with engine_held(found, ENGINE_IDS):
        head = checked_head(found, ENGINE_IDS, base_version)
        previous = (head.files.get(IDS_FILE, "") if head
                    else suricata.current(reached.sensors[0].runner, reached.sensors[0].config))
        sensors = written_to_sensors(text, previous, reached.sensors)
        reloaded = ids_reload_at(found)
        made = recorded_after(found, ENGINE_IDS, base_version, {IDS_FILE: text}, sensors, None, source, reloaded)
        return Applied(rule_set=made, sensors=sensors)


def apply_waf(found: Round, files: Mapping[str, str], base_version: int, source: str = SETUP) -> Applied:
    reached = wired(found)
    ruletest.checked_files(files, reached.waf)
    with engine_held(found, ENGINE_WAF):
        checked_head(found, ENGINE_WAF, base_version)
        try:
            merged = crs.apply(dict(files), reached.gateway, reached.waf)
        except crs.WafRefused as refused:
            raise ruletest.waf_refusal(refused) from refused
        reloaded = waf_reload_at(reached.gateway, reached.waf)
        return Applied(rule_set=recorded_after(found, ENGINE_WAF, base_version, merged, (), None, source, reloaded),
                       sensors=())


def record_live_waf(found: Round, source: str, live: Mapping[str, str] | None = None,
                    reloaded: float | None = None) -> RuleSet | None:
    gateway, waf = gateway_of(found)
    with engine_held(found, ENGINE_WAF):
        if live is None:
            live = crs.read(gateway, waf)
            reloaded = waf_reload_at(gateway, waf)
        with transaction.atomic():
            head = RuleSet.objects.select_for_update().filter(round=found, engine=ENGINE_WAF).order_by(
                "-version").first()
            if head is not None and head.sha == ruletest.files_sha(live):
                consumed(head, reloaded)
                return None
            return recorded(found, ENGINE_WAF, head, live, (), None, source, reloaded)


def consumed(rule_set: RuleSet, reloaded: float | None) -> None:
    if reloaded is not None and rule_set.reloaded != reloaded:
        rule_set.reloaded = reloaded
        rule_set.save(update_fields=["reloaded"])


def record_live_ids(found: Round, source: str, live: str | None = None,
                    reloaded: float | None = None) -> RuleSet | None:
    runner, sensor = first_sensor(found)
    with engine_held(found, ENGINE_IDS):
        if live is None:
            live = suricata.current(runner, sensor)
            reloaded = ids_reload_at(found)
        files = {IDS_FILE: live}
        with transaction.atomic():
            head = RuleSet.objects.select_for_update().filter(round=found, engine=ENGINE_IDS).order_by(
                "-version").first()
            if head is not None and head.sha == ruletest.files_sha(files):
                consumed(head, reloaded)
                return None
            return recorded(found, ENGINE_IDS, head, files, ({"name": sensor.name, "ok": True},), None, source,
                            reloaded)


def apply_posture(found: Round) -> None:
    ruletest.forget_passed(wired(found))
    posture = (found.snapshot.get("round") or {}).get("posture") or found.snapshot.get("start_posture") or {}
    if posture.get("suricata_rules"):
        apply_ids(found, posture["suricata_rules"], version_of(found, ENGINE_IDS), source=SETUP)
    else:
        seed_baseline(found)
        record_live_ids(found, SETUP)
    reached = wired(found)
    given = dict(posture.get("waf_files") or {})
    starting = crs.stock(reached.gateway, reached.waf) | given
    if not crs.names_rule_engine(given, reached.waf):
        starting = crs.detection_only(starting, reached.waf)
    apply_waf(found, starting, version_of(found, ENGINE_WAF), source=SETUP)


def seed_baseline(found: Round) -> None:
    reached = substrate.range_of(found)
    for sensor in wired(found).sensors:
        try:
            suricata.seed(reached.baseline_rules(sensor.config.role), sensor.runner, sensor.config)
        except suricata.RuleApplyError as refused:
            raise errors.Unavailable(code="sensor_unavailable") from refused


def record_terminal_reload(found: Round) -> bool:
    with engine_held(found, ENGINE_WAF):
        waf = record_waf_terminal_reload(found)
    with engine_held(found, ENGINE_IDS):
        ids = record_ids_terminal_reload(found)
    for engine, work in ((ENGINE_WAF, answer_waf_reload), (ENGINE_IDS, answer_ids_reload)):
        checked_once(found, engine, work)
    return waf or ids


_reload_checks: set[tuple[int, str]] = set()
_reload_checks_lock = threading.Lock()


def checked_once(found: Round, engine: str, work) -> None:
    key = (found.pk, engine)
    with _reload_checks_lock:
        if key in _reload_checks:
            return
        _reload_checks.add(key)
    behind = settings.READ_IN_BACKGROUND

    def check() -> None:
        try:
            work(Round.objects.select_related("allocation").get(pk=key[0]) if behind else found)
        except Exception:
            logger.exception("round %s: answering a %s reload asked in the terminal failed", key[0], engine)
        finally:
            with _reload_checks_lock:
                _reload_checks.discard(key)
            if behind:
                connection.close()

    if behind:
        start_behind(check)
    else:
        check()


def defence_player(found: Round) -> Player | None:
    return Player.objects.filter(round=found, side=DEFENCE).first()


def one_line(value: Any) -> str:
    return " ".join(str(value).split())


def floor_refusal(found: Round, files: Mapping[str, str]) -> list[str]:
    setup = found.snapshot.get("round") or {}
    floor_rpm, floor_burst = setup.get("limit_floor_rpm"), setup.get("limit_floor_burst") or 0
    if not floor_rpm:
        return []
    below = crs.limits_below(files, floor_rpm, floor_burst, configured().waf)
    if not below:
        return []
    return ["floor", f"least {floor_rpm} {floor_burst}",
            *(one_line(f"limit {one.zone} {'-' if one.rate_rpm is None else one.rate_rpm} {one.burst}")
              for one in below)]


def request_line(kind: str, asked: Mapping[str, Any]) -> str:
    return one_line(f"{kind} {asked['method']} {asked.get('host') or '-'} {readable_path(asked['path'])}")


def waf_reload_lines(made: RuleTest) -> list[str]:
    result = made.result or {}
    if not made.syntax_ok:
        return ["invalid", *(one_line(f"error {one.get('path') or ''}:{one.get('line') or ''} {one.get('message', '')}")
                             for one in result.get("errors") or ())]
    if result.get("passed"):
        return ["pass"]
    rows = {row["case"]: row for row in result.get("cases") or ()}
    lines = ["fail"]
    lines += [request_line("request", asked)
              for case in result.get("failed_benign") or () if (asked := rows.get(case, {}).get("request"))]
    lines += [one_line(f"unrecorded {case}") for case in result.get("untested_benign") or ()]
    lines += [one_line(f"denied {address}") for address in result.get("denied_customers") or ()]
    if len(lines) == 1:
        lines.append("unrecorded -")
    mistake = result.get("mistake")
    if mistake is not None:
        lines.append(f"mistakes {MISTAKES_ALLOWED - mistake['left']} {MISTAKES_ALLOWED}")
    return lines


def answer_waf_reload(found: Round) -> None:
    gateway, waf = gateway_of(found)
    sha = crs.reload_asked(gateway, waf)
    if sha is None:
        return
    live = crs.read(gateway, waf)
    refused = (["changed"] if crs.loaded_sha(live, waf) != sha else []) or floor_refusal(found, live)
    if refused:
        if crs.claimed(gateway, waf, sha):
            crs.answer(gateway, waf, sha, refused)
        return
    player = defence_player(found)
    made = tested(found, player, ENGINE_WAF, live, recordings(found))
    if not crs.claimed(gateway, waf, sha):
        return
    crs.answer(gateway, waf, sha, waf_reload_lines(with_mistake(found, player, made)))


def answer_ids_reload(found: Round) -> None:
    node, sensor = sensor_node(found)
    sha = suricata.reload_asked(node, sensor)
    if sha is None:
        return
    snapshot = suricata.reloaded(node, sensor)
    if snapshot is None:
        suricata.answer(node, sensor, sha, ["changed"])
        return
    benign = {one.case: one for one in recordings(found) if not one.malicious}
    made = tested(found, defence_player(found), ENGINE_IDS, snapshot.text, list(benign.values()))
    alerted = [benign[case] for case in made.result.get("failed_benign") or () if case in benign]
    suricata.answer(node, sensor, sha, ["checked", *(
        request_line("alerted", asked)
        for asked in (ruletest.refused_request(one) for one in alerted if one.request.is_file()))])


def record_ids_terminal_reload(found: Round) -> bool:
    head = head_of(found, ENGINE_IDS)
    if head is None:
        return False
    try:
        snapshot = suricata.reloaded(*sensor_node(found))
        if snapshot is None or snapshot.at == head.reloaded:
            return False
        measured = suricata.refusals(snapshot.text)
        if measured:
            runner, sensor = first_sensor(found)
            suricata.seed(head.files.get(IDS_FILE, ""), runner, sensor)
            put_back(found, head, ENGINE_IDS, [one.message for one in measured], snapshot.at)
            return False
    except (errors.Unavailable, suricata.RuleApplyError):
        return False
    return record_live_ids(found, TERMINAL, snapshot.text, snapshot.at) is not None


def record_waf_terminal_reload(found: Round) -> bool:
    head = head_of(found, ENGINE_WAF)
    if head is None:
        return False
    gateway, waf = gateway_of(found)
    try:
        snapshot = crs.reloaded(gateway, waf)
        if snapshot is None or snapshot.at == head.reloaded:
            return False
        measured = crs.refusals(snapshot.files, waf)
        if measured:
            crs.apply(head.files, gateway, waf)
            put_back(found, head, ENGINE_WAF, [one["message"] for one in measured], snapshot.at)
            return False
    except (crs.WafUnreadable, crs.WafRefused):
        return False
    return record_live_waf(found, TERMINAL, snapshot.files, snapshot.at) is not None


def put_back(found: Round, head: RuleSet, engine: str, messages: Sequence[str], reloaded: float) -> None:
    consumed(head, reloaded)
    log.append(found.pk, "rule.refused", {"engine": engine, "version": head.version, "message": "; ".join(messages)},
               player_side=DEFENCE)


def close(found: Round) -> None:
    terminal.revoke_terminal(found)


PROBE_CAPTURES = "/tmp/cr-probes"


def detection_only(allocation: Allocation) -> dict[str, str]:
    reached = allocation_wired(allocation)
    files = crs.detection_only(crs.read(reached.gateway, reached.waf), reached.waf)
    try:
        return crs.apply(files, reached.gateway, reached.waf)
    except crs.WafRefused as refused:
        raise ruletest.waf_refusal(refused) from refused


def start_capture(allocation: Allocation, name: str, seconds: int) -> suricata.Capture:
    reached = allocation_wired(allocation)
    if not reached.sensors:
        raise errors.Unavailable(code="sensor_unavailable")
    sensor = reached.sensors[0]
    return suricata.capture(sensor.node, sensor.config, f"{PROBE_CAPTURES}/{name}.pcap", seconds)


def finish_capture(allocation: Allocation, held: suricata.Capture) -> bytes:
    sensor = allocation_wired(allocation).sensors[0]
    suricata.stop_capture(sensor.node, held)
    return suricata.captured(sensor.node, held)
