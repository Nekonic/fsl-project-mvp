from __future__ import annotations

import base64
import hashlib
import io
import json
import secrets
import logging
import tarfile
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from cr import errors
from cr.config import SensorConfig, WafConfig
from domain import verdicts
from domain.types import ENGINE_IDS, ENGINE_WAF, DetectionRecord
from sandbox import crs, suricata
from sandbox.runner import Runner
from telemetry import events as log
from training.models import RuleSet, RuleTest

logger = logging.getLogger(__name__)

CHECK_SCRATCH_ID = 999999
DEFENCE = "defence"
IDS_FILE = "local.rules"
STAGED = "staged"
STAGING_TIMEOUT = 300.0

_LOCKS: dict[tuple[int, str], threading.Lock] = {}
_GUARD = threading.Lock()


@dataclass(frozen=True)
class Sensor:
    config: SensorConfig
    runner: Runner
    node: Runner


@dataclass(frozen=True)
class Wired:
    sensors: tuple[Sensor, ...]
    gateway: Runner
    waf: WafConfig


@dataclass(frozen=True)
class Recording:
    case: str
    malicious: bool
    tool_case: bool
    expect: str | None
    marker: str
    in_manifest: bool
    folder: Path

    @property
    def pcap(self) -> Path:
        return self.folder / f"{self.case}.pcap"

    @property
    def request(self) -> Path:
        return self.folder / f"{self.case}.request.json"

    @property
    def response(self) -> Path:
        return self.folder / f"{self.case}.response.json"

    def recorded_for(self, engine: str) -> bool:
        if engine == ENGINE_WAF and self.tool_case:
            return self.in_manifest
        needed = self.pcap if engine == ENGINE_IDS else self.request
        return self.in_manifest and needed.is_file()

    def probe(self, engine: str) -> verdicts.Probe:
        return verdicts.Probe(case=self.case, malicious=self.malicious, marker=self.marker, expect=self.expect,
                              recorded=self.recorded_for(engine), tool_case=self.tool_case)


def sha(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


def files_sha(files: Mapping[str, str]) -> str:
    return sha(json.dumps(dict(files), sort_keys=True, separators=(",", ":"), ensure_ascii=False))


@contextmanager
def timed(round_id: int, engine: str, step: str) -> Iterator[None]:
    began = time.monotonic()
    try:
        yield
    finally:
        logger.info("round %s: %s rule test: %s took %.2f s", round_id, engine, step, time.monotonic() - began)


@contextmanager
def busy(allocation_id: int, engine: str) -> Iterator[None]:
    with _GUARD:
        lock = _LOCKS.setdefault((allocation_id, engine), threading.Lock())
    if not lock.acquire(blocking=False):
        raise errors.Conflict(code="test_busy")
    try:
        yield
    finally:
        lock.release()


def ids_errors(text: str, sensors: Sequence[Sensor]) -> list[dict]:
    found: list[dict] = []
    for sensor in sensors:
        for error in suricata.checked(text, sensor.runner, sensor.config):
            shown = {"path": "text", "code": suricata.RuleSyntax.code, "line": error.line, "message": error.message}
            if shown not in found:
                found.append(shown)
    return found


def waf_problems(found: Sequence[dict]) -> list[dict]:
    return [{"path": one["file"] or "files", "code": crs.WafRefused.code, "line": one["line"],
             "message": one["message"]} for one in found]


def refused_files(refused: crs.WafRefused) -> list[dict]:
    return [{"path": error.path or "files", "code": crs.WafRefused.code, "line": error.line,
             "message": error.params.get("message", str(refused))} for error in refused.errors]


def waf_refusal(refused: crs.WafRefused) -> errors.EngineRefused:
    return errors.EngineRefused(code=crs.WafRefused.code, errors=tuple(
        errors.FieldError(path=error["path"], code=error["code"], line=error["line"],
                          params={"message": error["message"]}) for error in refused_files(refused)))


def checked_files(files: Mapping[str, str], waf: WafConfig) -> dict[str, str]:
    try:
        return crs.checked(files, waf)
    except crs.WafRefused as refused:
        raise waf_refusal(refused) from refused


def waf_errors(files: Mapping[str, str], wired: Wired, scratch_id: int) -> list[dict]:
    try:
        return waf_problems(crs.scratch_check(dict(files), wired.gateway, wired.waf, scratch_id))
    except crs.WafRefused as refused:
        return refused_files(refused)


def files_of(engine: str, given: Any, wired: Wired) -> dict[str, str]:
    if engine == ENGINE_IDS:
        return {IDS_FILE: given}
    if not isinstance(given, Mapping):
        return {}
    return crs.read(wired.gateway, wired.waf) | {path: text for path, text in given.items() if path in wired.waf.files}


def pcap_bundle(recordings: Sequence[Recording]) -> bytes:
    bundle = io.BytesIO()
    with tarfile.open(fileobj=bundle, mode="w") as archive:
        for recording in sorted(recordings, key=lambda one: one.case):
            info = archive.gettarinfo(str(recording.pcap), arcname=f"{recording.case}.pcap")
            info.mtime = 0
            with recording.pcap.open("rb") as held:
                archive.addfile(info, held)
    return bundle.getvalue()


def staged_pcaps(node: Runner, scratch: str, recordings: Sequence[Recording]) -> dict[str, str]:
    bundle = pcap_bundle(recordings)
    folder = f"{scratch}/pcaps-{hashlib.sha256(bundle).hexdigest()[:16]}"
    if not node(["test", "-f", f"{folder}/{STAGED}"]).ok:
        ran = node(["sh", "-c", f"rm -rf {folder} && mkdir -p {folder} && base64 -d | tar -x -C {folder} "
                                f"&& touch {folder}/{STAGED}"],
                   stdin=base64.b64encode(bundle).decode(), timeout=STAGING_TIMEOUT)
        if not ran.ok:
            raise errors.Unavailable(code="sensor_unavailable")
    return {recording.case: f"{folder}/{recording.case}.pcap" for recording in recordings}


def ids_alerts(text: str, sensor: Sensor, recordings: Sequence[Recording], test_id: int) -> list[DetectionRecord]:
    if not recordings:
        return []
    found = suricata.offline_test(text, sensor.node, sensor.config,
                                  staged_pcaps(sensor.node, sensor.config.scratch, recordings), f"test-{test_id}")
    marker = {recording.case: recording.marker for recording in recordings}
    return [DetectionRecord(detection_id=f"{case}:{at}", timestamp=verdicts.RECORDING_TIME, src_ip=None,
                            marker=marker[case], engine=ENGINE_IDS, rule=alert["rule"], signature=alert["signature"])
            for case, alerts in found.items() for at, alert in enumerate(alerts)]


def probe_request(recording: Recording) -> dict:
    asked = json.loads(recording.request.read_text(encoding="utf-8"))
    request = {key: asked[key] for key in ("method", "host", "path", "headers", "body") if key in asked}
    answered = (json.loads(recording.response.read_text(encoding="utf-8"))
                if recording.response.is_file() else None)
    return {"marker": recording.marker, **request, "response": answered}


def sent_request(marker: str, meta: Mapping[str, Any]) -> dict:
    query = meta.get("query") or {}
    path = meta["path"] + (("&" if "?" in meta["path"] else "?") + urlencode(dict(query)) if query else "")
    return {"marker": marker, "method": meta["method"], "host": meta.get("host"), "path": path,
            "headers": dict(meta.get("headers") or {}), "body": meta.get("body"), "response": None}


def unseen_markers(attacks: Sequence[dict], test_id: int) -> dict[str, str]:
    return {attack["marker"]: f"replay-{test_id}-{secrets.token_hex(8)}" for attack in attacks}


def waf_replayed(files: Mapping[str, str], wired: Wired, recordings: Sequence[Recording], test_id: int,
                 attacks: Sequence[dict] = ()) -> dict[str, dict]:
    if not recordings and not attacks:
        return {}
    return crs.scratch_test(dict(files), wired.gateway, wired.waf, test_id,
                            [probe_request(recording) for recording in recordings] + list(attacks))


def waf_alerts(found: Mapping[str, dict]) -> list[DetectionRecord]:
    return [DetectionRecord(detection_id=f"{marker}:{at}", timestamp=verdicts.RECORDING_TIME, src_ip=None,
                            marker=marker, engine=ENGINE_WAF, rule=alert["rule"], signature=alert["signature"],
                            blocked=bool(answer.get("refused")))
            for marker, answer in found.items() for at, alert in enumerate(answer["alerts"])]


def refused_request(recording: Recording) -> dict:
    asked = json.loads(recording.request.read_text(encoding="utf-8"))
    return {"method": asked.get("method", ""), "host": asked.get("host"), "path": asked.get("path", ""),
            "body": asked.get("body")}


def shown(table: verdicts.VerdictTable, requests: Mapping[str, dict] | None = None) -> dict:
    requests = requests or {}
    return {
        "cases": [{"case": row.case, "malicious": row.malicious, "alerted": row.alerted, "refused": row.refused,
                   "corroborated": row.corroborated,
                   "alerts": [{"rule": rule, "signature": signature} for rule, signature in row.alerts],
                   "recorded_run": row.recorded_run,
                   **({"request": requests[row.case]} if row.case in requests else {})} for row in table.cases],
        "untested": [{"case": row.case, "reason": row.reason} for row in table.untested],
        "against_applied": [{"case": row.case, "was": row.was, "now": row.now} for row in table.against_applied],
    }


def table_of(result: Mapping[str, Any]) -> verdicts.VerdictTable:
    return verdicts.VerdictTable(
        cases=tuple(verdicts.CaseVerdict(case=row["case"], malicious=row["malicious"],
                                         alerted=bool(row.get("alerted")), refused=row.get("refused"),
                                         corroborated=row["corroborated"],
                                         alerts=tuple((alert["rule"], alert["signature"]) for alert in row["alerts"]),
                                         recorded_run=row["recorded_run"]) for row in result.get("cases", ())),
        untested=(),
        against_applied=(),
    )


def failed(found: Sequence[dict]) -> dict:
    return {"ok": False, "passed": False, "failed_benign": [], "untested_benign": [], "denied_customers": [],
            "actions": [], "errors": list(found), "cases": [],
            "untested": [], "against_applied": []}


def applied_table(round_id: int, engine: str) -> verdicts.VerdictTable | None:
    head = RuleSet.objects.filter(round_id=round_id, engine=engine).select_related("tested").order_by("-version").first()
    if head is None or head.tested is None or not head.same_as_tested or not head.tested.syntax_ok:
        return None
    return table_of(head.tested.result)


def origin_denied_markers(files: Mapping[str, str], wired: Wired, attacks: Sequence[dict]) -> list[str]:
    sent_from = [(marker, source) for attack in attacks if not attack.get("body_missing")
                 for marker, source in zip(attack.get("markers") or [attack["marker"]], attack.get("sources") or ())]
    denied = set(crs.denied_addresses(files, sorted({source for _, source in sent_from if source}), wired.waf))
    return [marker for marker, source in sent_from if source in denied]


def attack_lines(attacks: Sequence[dict], replayed: Mapping[str, dict], unseen: Mapping[str, str]) -> list[dict]:
    return [{"marker": marker, "method": attack["method"], "host": attack.get("host"), "path": attack["path"],
             "refused": bool(replayed.get(unseen[attack["marker"]], {}).get("refused"))}
            for attack in attacks if not attack.get("body_missing")
            for marker in attack.get("markers") or [attack["marker"]]]


def judged(engine: str, given: Any, wired: Wired, recordings: Sequence[Recording], test_id: int,
           round_id: int, attacks: Sequence[dict] = (), customers: Sequence[str] = ()) -> dict:
    tested = [recording for recording in recordings
              if verdicts.untested_reason(recording.probe(engine), engine) is None]
    benign = [recording for recording in tested if not recording.malicious]
    untested_benign = [recording.case for recording in recordings
                       if not recording.malicious and recording not in tested]
    if engine == ENGINE_IDS:
        with timed(round_id, engine, "replaying the recordings"):
            alerts = ids_alerts(given, wired.sensors[0], tested, test_id)
        alerted = {alert.marker for alert in alerts}
        failed_benign = [recording.case for recording in benign if recording.marker in alerted]
        actions = []
        origin_denied = []
        lines = []
        refused = frozenset()
        denied = []
        requests = {}
        deny_refused = []
    else:
        denied = crs.denied_addresses(given, customers, wired.waf)
        unseen = unseen_markers(attacks, test_id)
        with timed(round_id, engine, "replaying the recordings"):
            replayed = waf_replayed(given, wired, tested, test_id,
                                    [{**attack, "marker": unseen[attack["marker"]]} for attack in attacks])
        probed = {recording.marker for recording in tested}
        alerts = waf_alerts({marker: answer for marker, answer in replayed.items() if marker in probed})
        refused = frozenset(marker for marker in probed if replayed.get(marker, {}).get("refused"))
        failed_benign = [recording.case for recording in benign
                         if replayed.get(recording.marker, {}).get("refused")]
        actions = [{"marker": marker, "refused": bool(replayed.get(unseen[attack["marker"]], {}).get("refused"))}
                   for attack in attacks if not attack.get("body_missing")
                   for marker in attack.get("markers") or [attack["marker"]]]
        origin_denied = origin_denied_markers(given, wired, attacks)
        lines = attack_lines(attacks, replayed, unseen)
        requests = {recording.case: refused_request(recording) for recording in tested
                    if recording.marker in refused and recording.request.is_file()}
        deny_refused = [recording.case for recording in tested if replayed.get(recording.marker, {}).get("denied")]
    table = verdicts.table([recording.probe(engine) for recording in recordings], alerts, engine,
                           applied_table(round_id, engine), refused)
    return {"ok": True, "passed": bool(benign) and not failed_benign and not untested_benign and not denied,
            "failed_benign": failed_benign, "untested_benign": untested_benign, "denied_customers": denied,
            "actions": actions, "origin_denied": origin_denied, "attack_lines": lines, "errors": [],
            "deny_refused": deny_refused, **with_denies(shown(table, requests), deny_refused, round_id, engine)}


def with_denies(result: dict, deny_refused: Sequence[str], round_id: int, engine: str) -> dict:
    head = RuleSet.objects.filter(round_id=round_id, engine=engine).select_related("tested").order_by("-version").first()
    was_denied = set((head.tested.result.get("deny_refused") or ()) if head and head.tested else ())
    now_denied = set(deny_refused)
    return {**result, "against_applied": [{**change, "was_denied": change["was"] and change["case"] in was_denied,
                                           "now_denied": change["now"] and change["case"] in now_denied}
                                          for change in result["against_applied"]]}


def syntax_errors(engine: str, given: Any, wired: Wired, test_id: int) -> list[dict]:
    if engine == ENGINE_IDS:
        return ids_errors(given, wired.sensors)
    return waf_errors(given, wired, test_id)


def outcome(engine: str, given: Any, wired: Wired, recordings: Sequence[Recording], test_id: int,
            round_id: int, attacks: Sequence[dict] = (), customers: Sequence[str] = ()) -> dict:
    with timed(round_id, engine, "checking the syntax"):
        found_errors = syntax_errors(engine, given, wired, test_id)
    if found_errors:
        return failed(found_errors)
    try:
        return judged(engine, given, wired, recordings, test_id, round_id, attacks, customers)
    except crs.WafRefused as refused:
        return failed(refused_files(refused))


def permitted(engine: str, files: Mapping[str, str], wired: Wired) -> None:
    if engine == ENGINE_IDS:
        for sensor in wired.sensors:
            suricata.permit(sensor.node, sensor.config, suricata.loaded_sha(files[IDS_FILE]))
    else:
        crs.permit(wired.gateway, wired.waf, crs.loaded_sha(files, wired.waf))


def forget_passed(wired: Wired) -> None:
    crs.forget_passed(wired.gateway, wired.waf)
    for sensor in wired.sensors:
        suricata.forget_passed(sensor.node, sensor.config)


def run(found, player, engine: str, given: Any, recordings: Sequence[Recording], wired: Wired,
        attacks: Sequence[dict] = (), customers: Sequence[str] = ()) -> RuleTest:
    if engine == ENGINE_IDS and not wired.sensors:
        raise errors.Unavailable(code="sensor_unavailable")
    with busy(found.allocation_id, engine):
        files = files_of(engine, given, wired)
        made = RuleTest.objects.create(round=found, player=player, engine=engine, sha=files_sha(files), files=files)
        try:
            result = outcome(engine, given if engine == ENGINE_IDS else files, wired, recordings, made.pk, found.pk,
                             attacks, customers)
            if result["passed"]:
                permitted(engine, files, wired)
        except BaseException:
            made.delete()
            raise
        made.syntax_ok, made.result = result["ok"], result
        made.save(update_fields=["syntax_ok", "result"])
        log.append(found.pk, "rule.tested", {"test": made.pk, "engine": engine, "ok": result["ok"],
                                             "passed": result["passed"]},
                   player_side=DEFENCE)
    return made


def check_waf(found, files: Mapping[str, str], wired: Wired) -> list[dict]:
    with busy(found.allocation_id, ENGINE_WAF):
        return waf_errors(files, wired, CHECK_SCRATCH_ID)
