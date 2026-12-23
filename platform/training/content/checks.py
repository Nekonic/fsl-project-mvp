from __future__ import annotations

import json
import logging
import shutil
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.db import connection, transaction
from django.utils import timezone

from cr import errors
from domain import collect
from domain.types import ENGINE_WAF
from domain.wargames import benign_answered as benign_answered_by
from sandbox import service as sandbox
from sandbox import substrate
from sandbox.stack_plan import SITE_ROLE
from scoring import baseline as referee
from telemetry import alerts as marked_alerts
from training.attack import actions as attack
from training.content import catalog, problems
from training.content import wargames as stored
from training.defence import rules as defence
from training.models import Allocation, WargameVersion
from training.round import allocation as allocations

RUNNING, PASSED, FAILED = stored.RUNNING, stored.PASSED, stored.FAILED
STATES = (RUNNING, PASSED, FAILED)
HTTP_SECONDS = 30
TOOL_SECONDS = 900
CLOSE_GRACE = timedelta(seconds=120)
CLOCK_SKEW_SECONDS = 2.0
JUDGE_OWNER = "root"
JUDGE_MODE = 0o700
DETAIL_LONGEST = 500
ALERTS_LISTED = 50
LIVE_WAIT_SECONDS = 15.0
LIVE_EVERY_SECONDS = 1.0
COLLECT_SECONDS = 300.0

SITE_BAKED = "site_baked"
RANGE_READY = "range_ready"
PAGES_COLLECTED = "pages_collected"
IDS_RULES = "ids_rules"
TARGET_CLOCK = "target_clock"
JUDGE_FILE = "judge_file"
RESET_VALUES = "reset_values"
CHECK_CLEAN = "check_clean"
BENIGN_ANSWERED = "benign_answered"
ATTACK_ALERTED = "attack_alerted"
OBJECTIVE_LOST = "objective_lost"
CHECK_INTERRUPTED = "check_interrupted"
MADE_BY_THE_BAKE = (RANGE_READY, JUDGE_FILE, RESET_VALUES)
NOTE_OF_CODE = {"range_quota_full": "no_range"}
CODES = (SITE_BAKED, RANGE_READY, IDS_RULES, TARGET_CLOCK, JUDGE_FILE, RESET_VALUES, CHECK_CLEAN, PAGES_COLLECTED,
         BENIGN_ANSWERED, ATTACK_ALERTED, OBJECTIVE_LOST, CHECK_INTERRUPTED)
RAW = "raw"
NOTES = ("", RAW, "bake_step", "no_range", "pages", "at_line", "seconds", "values", "lost_before", "answered", "alerted",
         "taken", "not_taken", "not_aimed", "check_printed", "check_not_printed", "owner_mode", "ssh_exit")
FAILURES = (errors.DomainError, OSError, ValueError)

logger = logging.getLogger(__name__)
baking: set[int] = set()
pause = time.sleep
range_wait = None
clock = time.time
ticking = time.monotonic


def threaded(work: Callable[[], None]) -> None:
    def run() -> None:
        try:
            work()
        finally:
            connection.close()

    threading.Thread(target=run, daemon=True, name="cr-check").start()


def said(failed: BaseException) -> str:
    return f"{getattr(failed, 'code', type(failed).__name__)}: {failed}"


def line(code: str, passed: bool, detail: object = "", subject: str = "", note: str = "",
         params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"code": code, "subject": subject, "passed": bool(passed), "detail": str(detail)[:DETAIL_LONGEST],
            "note": note, "params": dict(params or {})}


def alert_of(said: object) -> dict[str, str]:
    if isinstance(said, Mapping):
        return {"engine": str(said.get("engine", "")), "rule": str(said.get("rule", "")),
                "signature": str(said.get("signature", ""))}
    engine, _, rest = str(said).partition(" ")
    rule, _, signature = rest.partition(" ")
    return {"engine": engine, "rule": rule, "signature": signature}


def structured(params: object) -> dict[str, Any]:
    kept = dict(params) if isinstance(params, Mapping) else {}
    if isinstance(kept.get("alerts"), list):
        kept["alerts"] = [{**alert_of(one.get("alert", one)), "count": int(one.get("count", 1))}
                          for one in kept["alerts"] if isinstance(one, Mapping)]
    return kept


def noted(lines: object) -> list[dict[str, Any]]:
    return [{"note": RAW, **one, "params": structured(one.get("params"))} for one in lines if isinstance(one, Mapping)] \
        if isinstance(lines, list) else []


def counted(alerts) -> list[dict[str, Any]]:
    keyed = Counter((one["engine"], one["rule"], one["signature"]) for one in map(alert_of, alerts))
    return [{"engine": engine, "rule": rule, "signature": signature, "count": times}
            for (engine, rule, signature), times in keyed.most_common(ALERTS_LISTED)]


def running(wargame_id: str) -> Allocation | None:
    return Allocation.objects.filter(purpose=allocations.CHECK, wargame_id=wargame_id, closed=None).first()


def held_alone(wargame_id: str, own: int | None = None) -> None:
    if stored.stored().select_for_update().filter(pk=wargame_id).first() is None:
        raise errors.NotFound(code="not_found", path="wargame")
    if stored.being_checked(wargame_id, own):
        raise errors.Conflict(code="check_running")


def start(wargame_id: str, user) -> Allocation:
    settle()
    version = stored.latest(stored.stored_wargame(wargame_id))
    if version is None:
        raise errors.NotFound(code="not_found", path="wargame")
    if "docker" not in version.document or version.document.get("image"):
        return opened(version, user)
    with transaction.atomic():
        held_alone(wargame_id)
        baking.add(version.pk)
        begun(version, None)
    threaded(lambda: baked(version, user))
    return Allocation(wargame_id=wargame_id, checked_version=version.number)


def begun(version: WargameVersion, allocation: int | None, baking_shown: Mapping[str, Any] | None = None) -> None:
    kept = baking_shown or {}
    WargameVersion.objects.filter(pk=version.pk).update(check_result={
        "state": RUNNING, "allocation": allocation, "started": kept.get("started") or timezone.now().isoformat(),
        "finished": None, "lines": kept.get("lines") or []})


def opened(version: WargameVersion, user, baking_shown: Mapping[str, Any] | None = None) -> Allocation:
    if running(version.wargame_id) is not None:
        raise errors.Conflict(code="check_running")
    own = version.pk if baking_shown else None
    held = allocations.open_check(user, version.wargame_id, version.number,
                                  lambda wargame_id: held_alone(wargame_id, own), CLOSE_GRACE)
    begun(version, held.pk, baking_shown)
    threaded(lambda: checked(held.pk, version.pk))
    return held


def baked(version: WargameVersion, user) -> None:
    lines = Lines(version.pk, None)
    try:
        image = sandbox.bake_site(version.wargame_id, version.number, version.document["docker"])
        stored.filled_in(version.pk, image=image)
        lines.add(SITE_BAKED, True)
        version.refresh_from_db()
        opened(version, user, result_of(version))
    except Exception as failed:
        logger.warning("the check of %s version %s ended before its range opened: %s", version.wargame_id, version.number,
                       said(failed), exc_info=not isinstance(failed, errors.DomainError))
        if lines.held:
            lines.add(RANGE_READY, False, said(failed), note=NOTE_OF_CODE.get(getattr(failed, "code", ""), RAW))
        elif isinstance(failed, sandbox.NotBaked):
            lines.add(SITE_BAKED, False, failed.told, note="bake_step", params={"step": failed.step})
        else:
            lines.add(SITE_BAKED, False, said(failed), note=RAW)
        lines.finish()
        site_images_dropped(version.wargame_id)
    finally:
        baking.discard(version.pk)


def site_images_dropped(wargame_id: str) -> None:
    try:
        if not stored.baked_or_booted(wargame_id):
            sandbox.drop_site_images(wargame_id, stored.site_images_kept(wargame_id))
    except Exception:
        logger.exception("the old site images of %s were not deleted", wargame_id)


def image_given_up(version: WargameVersion) -> None:
    with transaction.atomic():
        found = stored.stored().select_for_update().filter(pk=version.wargame_id).first()
        if found is not None and not stored.baked_or_booted(found.pk):
            stored.filled_in(version.pk, image=None)


def result_of(version: WargameVersion) -> dict[str, Any]:
    return dict(version.check_result) if isinstance(version.check_result, Mapping) else {}


def progress(wargame_id: str) -> dict[str, Any]:
    settle()
    found = stored.stored_wargame(wargame_id)
    held = running(wargame_id)
    version = (stored.checks_running(wargame_id).order_by("-number").first()
               or (found.versions.filter(number=held.checked_version).first() if held else None) or stored.latest(found))
    if version is None:
        raise errors.NotFound(code="not_found", path="wargame")
    result = result_of(version)
    lines = result.get("lines")
    return {"wargame": found.pk, "version": version.number, "check_state": version.check_state,
            "state": result.get("state") if result.get("state") in STATES else None,
            "allocation": result.get("allocation") if result.get("state") in STATES else None,
            "started": result.get("started"), "finished": result.get("finished"),
            "lines": noted(lines)}


class Lines:
    def __init__(self, version_id: int, allocation_id: int | None, held: list[dict[str, Any]] | None = None):
        self.version_id, self.allocation_id = version_id, allocation_id
        self.held: list[dict[str, Any]] = list(held or ())

    def add(self, code: str, passed: bool, detail: object = "", subject: str = "", note: str = "",
            params: Mapping[str, Any] | None = None) -> bool:
        self.held.append(line(code, passed, detail, subject, note, params))
        self.stored()
        return bool(passed)

    @property
    def passed(self) -> bool:
        return bool(self.held) and all(one["passed"] for one in self.held)

    def recounted(self, pages: int) -> None:
        self.held = [line(PAGES_COLLECTED, True, f"{pages} pages", note="pages", params={"count": pages})
                     if one["code"] == PAGES_COLLECTED else one for one in self.held]

    def failed_at(self, codes: tuple[str, ...]) -> bool:
        return any(one["code"] in codes and not one["passed"] for one in self.held)

    def stored(self, state: str = RUNNING) -> bool:
        with transaction.atomic():
            version = WargameVersion.objects.select_for_update().filter(pk=self.version_id).first()
            result = result_of(version) if version is not None else {}
            if result.get("allocation") != self.allocation_id or result.get("state") != RUNNING:
                return False
            version.check_result = {**result, "state": state, "lines": list(self.held),
                                    "finished": None if state == RUNNING else timezone.now().isoformat()}
            if state != RUNNING:
                version.check_state = state
            version.save(update_fields=["check_result", "check_state"])
            if state == PASSED:
                problems.first_problem(version)
        if self.allocation_id is not None:
            allocations.changed(self.allocation_id)
        return True

    def finish(self) -> None:
        passed = self.passed
        counted = stored.first_to_pass(self.version_id) if passed else ""
        if self.stored(PASSED if passed else FAILED):
            stored.forget()
            if counted:
                allocations.within_the_slots(counted)
            if passed:
                allocations.refill_soon()
            stored.probes_trimmed(self.version_id)


def deleted(wargame_id: str) -> None:
    settle()
    from_docker = stored.delete(wargame_id)
    allocations.refill_soon()
    if from_docker:
        threaded(lambda: site_images_dropped(wargame_id))


def still_running(allocation_id: int) -> bool:
    return WargameVersion.objects.filter(check_result__state=RUNNING, check_result__allocation=allocation_id).exists()


def settle(at: datetime | None = None) -> list[int]:
    now = at or timezone.now()
    ended = []
    for version in WargameVersion.objects.filter(check_result__state=RUNNING):
        if version.pk in baking:
            continue
        result = result_of(version)
        held = Allocation.objects.filter(pk=result.get("allocation")).first()
        if held is not None and held.closed is not None and now - held.closed < CLOSE_GRACE:
            continue
        if held is not None and held.closed is None:
            if held.pk in allocations.kept_open or held.expires_at >= now:
                continue
            allocations.close_allocation(held, "allocation_expired")
        lines = Lines(version.pk, result.get("allocation"), [
            *(result.get("lines") or []), line(CHECK_INTERRUPTED, False, "the check stopped before it ended")])
        lines.finish()
        ended.append(version.pk)
    return ended


def checked(allocation_id: int, version_id: int) -> None:
    held = Allocation.objects.get(pk=allocation_id)
    version = WargameVersion.objects.get(pk=version_id)
    lines = Lines(version_id, allocation_id, result_of(version).get("lines"))
    with allocations.keeping_open(held):
        try:
            ran_through(held, version, lines)
        except Exception as failed:
            logger.exception("check of %s version %s on allocation %s failed", version.wargame_id, version.number,
                             allocation_id)
            lines.add(CHECK_INTERRUPTED, False, said(failed), note=RAW)
        finally:
            try:
                lines.finish()
            finally:
                allocations.close_allocation(held)
    if "docker" in version.document:
        if version.check_state != PASSED and lines.failed_at(MADE_BY_THE_BAKE):
            image_given_up(version)
        site_images_dropped(version.wargame_id)


def reacher(held: Allocation):
    reached = substrate.allocation_range(held)
    return lambda role: reached.runner(role)


def ran_through(held: Allocation, version: WargameVersion, lines: Lines) -> None:
    declared = catalog.built(version.wargame_id, version.number, version.document)
    reach = range_ready(held, lines)
    if reach is None or not ids_rules(held, declared, lines):
        return
    target_clock(reach, lines)
    for name in declared.judge_files:
        judge_file(name, reach, lines)
    values = reset_values(declared, reach, lines)
    clean = check_clean(declared, reach, lines)
    if "docker" in version.document and not declared.benign_requests:
        version = pages_collected(held, declared, version, values, lines)
        declared = catalog.built(version.wargame_id, version.number, version.document)
        if not declared.benign_requests:
            return
    final = stored.probes_folder(version.wargame_id, version.number)
    folder = final.with_name(f"{final.name}.partial-{held.pk}")
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        recorded(held, declared, version, reach, folder, final, values, clean, lines)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def recorded(held: Allocation, declared: catalog.Wargame, version: WargameVersion, reach, folder: Path, final: Path,
             values: Mapping[str, str], clean: bool, lines: Lines) -> None:
    benign = [case for case in declared.round_cases if not case["malicious"]]
    attacks = [case for case in declared.round_cases if case["malicious"]]
    sent = {case["name"]: fired(held, declared, case, folder, values) for case in benign + attacks}
    changed = pages_that_changed(version, benign, sent)
    if changed and len(changed) < len(benign):
        benign = [case for case in benign if case["name"] not in changed]
        sent = {name: one for name, one in sent.items() if name not in changed}
        lines.recounted(len(benign))
        for left_out in (path for name in changed for path in folder.glob(f"{name}.*")):
            left_out.unlink()
    written(folder, stored.MANIFEST, {"image": declared.target_image, "version": version.number,
                                      "recorded_at": timezone.now().isoformat(),
                                      "cases": {name: one["manifest"] for name, one in sent.items()
                                                if "manifest" in one}})
    alerts = replayed_alerts(held, declared, folder, sent)
    for case in benign:
        benign_answered(case, sent[case["name"]], alerts, lines)
    for case in attacks:
        attack_alerted(case, sent[case["name"]], alerts, lines)
    objectives_lost(declared, reach, sent, values, clean, lines)
    moved_into(folder, final)


def pages_that_changed(version: WargameVersion, benign: list[Mapping[str, Any]], sent: Mapping[str, dict]) -> set[str]:
    if "docker" not in version.document:
        return set()
    entries = version.document.get("benign_requests") or []
    asked = {entry["name"] for entry in entries if collect.collected(entry)}
    changed = {case["name"] for case in benign if case["name"] in asked and not answered(case, sent[case["name"]])}
    if changed:
        logger.info("%s version %s: %s answered the recording otherwise and are no normal requests", version.wargame_id,
                    version.number, ", ".join(sorted(changed)))
        stored.filled_in(version.pk, benign_requests=[entry for entry in entries if entry["name"] not in changed] or None)
    return changed


def range_ready(held: Allocation, lines: Lines):
    try:
        allocations.wait_until_ready(held, range_wait)
        reach = reacher(held)
        ran = reach(SITE_ROLE)(["true"], timeout=60)
        if not ran.ok:
            lines.add(RANGE_READY, False, f"ssh exit {ran.exit_code}", note="ssh_exit", params={"exit_code": ran.exit_code})
            return None
        defence.detection_only(held)
    except FAILURES as failed:
        lines.add(RANGE_READY, False, said(failed), note=RAW)
        return None
    lines.add(RANGE_READY, True)
    return reach


def ids_rules(held: Allocation, declared: catalog.Wargame, lines: Lines) -> bool:
    try:
        refused = defence.ids_rules_refused(held, declared.ids_rules)
    except FAILURES as failed:
        lines.add(IDS_RULES, False, said(failed), note=RAW)
        return False
    for error in refused:
        lines.add(IDS_RULES, False, error.message, note="at_line" if error.line else RAW,
                  params={"line": error.line} if error.line else None)
    if not refused:
        lines.add(IDS_RULES, True)
    return not refused


def target_clock(reach, lines: Lines) -> None:
    try:
        before = clock()
        ran = reach(SITE_ROLE)(["date", "+%s.%N"], timeout=30)
        after = clock()
        offset = float(ran.output.strip()) - (before + after) / 2
    except FAILURES as failed:
        lines.add(TARGET_CLOCK, False, said(failed), note=RAW)
        return
    lines.add(TARGET_CLOCK, ran.ok and abs(offset) <= CLOCK_SKEW_SECONDS, f"{offset:+.1f} s", note="seconds",
              params={"seconds": f"{offset:+.1f}"})


def judge_file(name: str, reach, lines: Lines) -> None:
    try:
        found = referee.judge_file_stat(name, reach)
    except FAILURES as failed:
        lines.add(JUDGE_FILE, False, said(failed), name, RAW)
        return
    lines.add(JUDGE_FILE, found.owner == JUDGE_OWNER and found.mode == JUDGE_MODE, f"{found.owner} {found.mode:o}",
              name, "owner_mode", {"owner": found.owner, "mode": f"{found.mode:o}", "expected_owner": JUDGE_OWNER,
                                   "expected_mode": f"{JUDGE_MODE:o}"})


def objectives_of(declared: catalog.Wargame) -> list[dict[str, Any]]:
    return [{"key": tier.key, "name": tier.name, "rule": tier.rule} for tier in declared.objectives]


def reset_values(declared: catalog.Wargame, reach, lines: Lines) -> dict[str, str]:
    if referee.RESET not in declared.judge_files:
        return {}
    named = sorted({str(tier.rule["account"]) for tier in declared.objectives
                    if tier.rule.get("judge") == referee.VALUES_ACCOUNT})
    try:
        values = referee.ground_truth({"judge_files": [referee.RESET]}, reach, objectives_of(declared))["values"]
    except FAILURES as failed:
        lines.add(RESET_VALUES, False, said(failed), note=RAW)
        return {}
    lines.add(RESET_VALUES, bool(values), f"{len(values)} values" + (f", naming {', '.join(named)}" if named else ""),
              note="values", params={"count": len(values), "accounts": named})
    return dict(values)


def check_clean(declared: catalog.Wargame, reach, lines: Lines) -> bool:
    if referee.CHECK not in declared.judge_files:
        return True
    try:
        lost = referee.lost_now(objectives_of(declared), reach)
    except FAILURES as failed:
        lines.add(CHECK_CLEAN, False, said(failed), note=RAW)
        return False
    return lines.add(CHECK_CLEAN, not lost, ", ".join(lost) or "nothing lost", note="lost_before" if lost else "",
                     params={"objectives": list(lost)} if lost else None)


def pages_collected(held: Allocation, declared: catalog.Wargame, version: WargameVersion, values: Mapping[str, str],
                    lines: Lines) -> WargameVersion:
    until, unread = ticking() + COLLECT_SECONDS, ""

    def fetch(path: str) -> collect.Answer | None:
        nonlocal unread
        if ticking() > until:
            return None
        try:
            probed = attack.fire_benign_probe(held, {"hosts": list(declared.hosts)},
                                              {"name": "page", "request": {"method": "GET", "path": path}},
                                              f"check-{uuid.uuid4().hex[:12]}", collect.LARGEST_PAGE)
        except FAILURES as failed:
            unread = f"; {path}: {said(failed)}"
            return None
        return (probed.status, probed.moved, probed.body) if probed.whole else None

    found = collect.pages(declared.public_url, fetch, tuple(value for value in values.values() if value),
                          frozenset(case.name for case in declared.cases))
    if found:
        version = stored.filled_in(version.pk, benign_requests=found)
    lines.add(PAGES_COLLECTED, bool(found), f"{len(found)} pages{unread}", note="pages", params={"count": len(found)})
    return version


def written(folder: Path, name: str, document: Mapping[str, Any]) -> None:
    (folder / name).write_text(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                               encoding="utf-8")


def hidden(value, truth: Mapping[str, str]):
    return referee.redact(value, truth) if isinstance(value, str) else value


def fired(held: Allocation, declared: catalog.Wargame, case: Mapping[str, Any], folder: Path,
          truth: Mapping[str, str]) -> dict[str, Any]:
    name, tool_case = case["name"], "tool" in case
    marker = f"check-{uuid.uuid4().hex[:12]}"
    since = timezone.now()
    try:
        capture = defence.start_capture(held, name, TOOL_SECONDS if tool_case else HTTP_SECONDS)
        try:
            probed = attack.fire_probe(held, {"hosts": list(declared.hosts)}, case, marker)
        finally:
            (folder / f"{name}.pcap").write_bytes(defence.finish_capture(held, capture))
    except FAILURES as failed:
        logger.warning("check on allocation %s: %s was not sent: %s", held.pk, name, failed)
        return {"error": said(failed)}
    if probed.request is not None:
        written(folder, f"{name}.request.json", {key: hidden(value, truth) for key, value in probed.request.items()})
        written(folder, f"{name}.response.json", {"status": probed.status,
                                                  "body": referee.redact(probed.body, truth)})
    found = {"status": probed.status, "text": probed.body or probed.output, "tool_case": tool_case,
             "manifest": {"marker": marker, "malicious": bool(case.get("malicious")), "tool_case": tool_case}}
    return {**found, **live_waf(held, marker, since)} if tool_case else found


def live_waf(held: Allocation, marker: str, since: datetime) -> dict[str, Any]:
    try:
        watch = marked_alerts.Marked(held.slot, since)
        began, seen = ticking(), None
        while True:
            watch.read()
            found = [{"rule": one["rule"], "signature": one["signature"]} for one in watch.of(marker)
                     if one["engine"] == ENGINE_WAF]
            if (found and found == seen) or ticking() - began >= LIVE_WAIT_SECONDS:
                return {"live": found}
            seen = found
            pause(LIVE_EVERY_SECONDS)
    except FAILURES as failed:
        logger.warning("check on allocation %s: the WAF alerts of %s were not read: %s", held.pk, marker, failed)
        return {"live_error": said(failed)}


def replayed_alerts(held: Allocation, declared: catalog.Wargame, folder: Path,
                    sent: Mapping[str, dict]) -> dict[str, dict]:
    listed = [{"case": case.name, "malicious": case.malicious, "tool_case": case.tool_case, "expect": case.expect,
               "marker": sent[case.name]["manifest"]["marker"]}
              for case in declared.cases if "manifest" in sent.get(case.name, {})]
    live = {name: one["live"] for name, one in sent.items() if "live" in one}
    try:
        found = defence.check_alerts(held, declared.ids_rules, folder, listed, live)
    except FAILURES as failed:
        logger.warning("check on allocation %s: the recordings were not replayed: %s", held.pk, failed)
        return {one["case"]: {"survived": False, "alerts": [], "error": said(failed)} for one in listed}
    return {name: {**one, "error": sent[name]["live_error"]}
            if "live_error" in sent.get(name, {}) and not one.get("survived") else one for name, one in found.items()}


def alerts_said(found: Mapping[str, Any]) -> str:
    listed = counted(found.get("alerts") or ())
    return found.get("error") or "; ".join(
        f"{one['engine']} {one['rule']} {one['signature']}" + ("" if one["count"] == 1 else f" x{one['count']}")
        for one in listed) \
        or "no alert"


def answered(case: Mapping[str, Any], sent: Mapping[str, Any]) -> bool:
    return "error" not in sent and benign_answered_by(case, sent["status"], sent.get("text") or "")


def benign_answered(case: Mapping[str, Any], sent: Mapping[str, Any], alerts: Mapping[str, dict],
                    lines: Lines) -> None:
    name = case["name"]
    if "error" in sent:
        lines.add(BENIGN_ANSWERED, False, sent["error"], name, RAW)
        return
    raised = (alerts.get(name) or {}).get("alerts") or ()
    held = answered(case, sent)
    missing = case.get("expected_text") if held is False and case.get("expected_text") and \
        str(case["expected_text"]) not in (sent.get("text") or "") else None
    detail = (f"{sent['status']}" + (f", expected {case['expected_status']}" if "expected_status" in case else "")
              + (f"; missing {missing!r}" if missing else "") + (f"; alerts: {alerts_said({'alerts': raised})}" if raised else ""))
    found = {"status": sent["status"], **({"expected_status": case["expected_status"]} if "expected_status" in case
                                          else {}), **({"missing": str(missing)} if missing else {}),
             "alerts": counted(raised)}
    lines.add(BENIGN_ANSWERED, held, detail, name, "answered", found)


def attack_alerted(case: Mapping[str, Any], sent: Mapping[str, Any], alerts: Mapping[str, dict],
                   lines: Lines) -> None:
    name = case["name"]
    if "error" in sent:
        lines.add(ATTACK_ALERTED, False, sent["error"], name, RAW)
        return
    found = alerts.get(name) or {}
    lines.add(ATTACK_ALERTED, bool(found.get("survived")), f"expect {case.get('expect')!r}: {alerts_said(found)}",
              name, RAW if found.get("error") else "alerted",
              None if found.get("error") else {"expect": case.get("expect"), "alerts": counted(found.get("alerts") or ())})


def objectives_lost(declared: catalog.Wargame, reach, sent: Mapping[str, dict], values: Mapping[str, str],
                    clean: bool, lines: Lines) -> None:
    checked_lost: list[str] | None = None
    unread = "check is none of the judge files"
    if referee.CHECK in declared.judge_files:
        try:
            checked_lost = referee.lost_now(objectives_of(declared), reach)
        except FAILURES as failed:
            unread = said(failed)
    for tier in declared.objectives:
        aimed = list(tier.rule.get("cases") or ())
        if not aimed and "docker" in declared.document and not declared.document.get("attack_requests"):
            continue
        if not aimed:
            lines.add(OBJECTIVE_LOST, False, "no attack request aims at it", tier.key, "not_aimed")
        elif tier.rule.get("judge") == referee.CHECK:
            if checked_lost is None:
                lines.add(OBJECTIVE_LOST, False, unread, tier.key, RAW)
            else:
                fell = clean and tier.key in checked_lost
                lines.add(OBJECTIVE_LOST, fell, "check printed it lost" if fell else "check did not print it lost",
                          tier.key, "check_printed" if fell else "check_not_printed")
        else:
            took = [name for name in aimed if "text" in sent.get(name, {})
                    and referee.takes(tier.rule, sent[name]["text"], values)]
            lines.add(OBJECTIVE_LOST, bool(took), f"taken by {', '.join(took)}" if took else
                      "no aimed attack's answer held the values", tier.key, "taken" if took else "not_taken",
                      {"requests": took} if took else None)


def moved_into(folder: Path, final: Path) -> None:
    old = final.with_name(f"{final.name}.old-{folder.name.rpartition('-')[2]}")
    if final.exists():
        final.rename(old)
    folder.rename(final)
    shutil.rmtree(old, ignore_errors=True)
