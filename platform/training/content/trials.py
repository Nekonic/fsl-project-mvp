from __future__ import annotations

import threading
import time
import uuid
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

from django.utils import timezone

from cr import errors
from cr.config import TRY_RANGE_IDLE_SECONDS, site_name, site_url
from domain.types import ENGINE_IDS, ENGINE_WAF
from domain.wargames import ATTACK, TRIED_KINDS, TRIED_NAME, benign_answered, tried_errors
from scoring import baseline as referee
from telemetry import alerts as marked_alerts
from training.attack import actions as attack
from training.content import catalog, checks
from training.content import wargames as stored
from training.defence import rules as defence
from training.models import Allocation, WargameVersion
from training.round import allocation as allocations

TRY = allocations.TRY
BUILDING, READY, CLOSED = "building", "ready", "closed"
STATES = (BUILDING, READY, CLOSED)
KINDS = TRIED_KINDS
ENGINES = (ENGINE_IDS, ENGINE_WAF)
BODY_SHOWN = 4000
ALERTS_WAIT_SECONDS = 15.0
ALERTS_EVERY_SECONDS = 1.0
VALUE_JUDGES = referee.VALUE_JUDGES
FAILURES = checks.FAILURES
BUILT_FROM = ("target_image", "port", "ids_rules")

pause = time.sleep
clock = time.monotonic
detection_only_on: set[int] = set()
trying_on: set[int] = set()
trying_guard = threading.Lock()


class AlreadyOpen(errors.Conflict):
    def __init__(self, held: Allocation):
        super().__init__(code="conflict", path="range")
        self.held = held


def idle() -> timedelta:
    return timedelta(seconds=TRY_RANGE_IDLE_SECONDS)


def open_one(wargame_id: str) -> Allocation | None:
    return Allocation.objects.filter(purpose=TRY, wargame_id=wargame_id, closed=None).order_by("-pk").first()


def last_one(wargame_id: str) -> Allocation | None:
    return Allocation.objects.filter(purpose=TRY, wargame_id=wargame_id).order_by("-pk").first()


def kept_alive(held: Allocation) -> Allocation:
    Allocation.objects.filter(pk=held.pk, closed=None).update(expires_at=timezone.now() + idle())
    held.refresh_from_db()
    return held


def version_saved(wargame_id: str) -> None:
    held = open_one(wargame_id)
    if held is not None:
        allocations.changed(held.pk)


def still_open(held: Allocation) -> bool:
    return not (allocations.close_if_failed(held) or allocations.close_if_expired(held)) and held.closed is None


def declared_version(version: WargameVersion) -> catalog.Wargame:
    return catalog.built(version.wargame_id, version.number, version.document)


def built_from(declared: catalog.Wargame) -> tuple:
    return tuple(getattr(declared, part) for part in BUILT_FROM)


def versions(held: Allocation) -> tuple[WargameVersion, WargameVersion | None]:
    built_on = WargameVersion.objects.get(wargame_id=held.wargame_id, number=held.checked_version)
    return built_on, stored.latest(held.wargame)


def outdated(built_on: WargameVersion, latest: WargameVersion | None) -> bool:
    return latest is not None and latest.number != built_on.number and built_from(
        declared_version(latest)) != built_from(declared_version(built_on))


def state(held: Allocation) -> dict[str, Any]:
    phase = CLOSED if held.closed is not None else READY if allocations.ready(held) else BUILDING
    return {"wargame": held.wargame_id, "version": held.checked_version, "allocation": held.pk, "state": phase,
            "outdated": phase != CLOSED and outdated(*versions(held)),
            "site": site_url(site_name(held.wargame_id)), "opened": held.opened, "expires_at": held.expires_at,
            "closed": held.closed, "closed_reason": held.closed_reason}


def held_alone(wargame_id: str) -> None:
    if stored.stored().select_for_update().filter(pk=wargame_id).first() is None:
        raise errors.NotFound(code="not_found", path="wargame")
    found = open_one(wargame_id)
    if found is not None:
        raise AlreadyOpen(found)


def open_range(wargame_id: str, user) -> tuple[dict[str, Any], bool]:
    version = stored.latest(stored.stored_wargame(wargame_id))
    if version is None:
        raise errors.NotFound(code="not_found", path="wargame")
    if not declared_version(version).target_image:
        raise errors.Invalid(code="wargame_not_checked", path="wargame")
    held = open_one(wargame_id)
    if held is not None and still_open(held):
        return state(kept_alive(held)), False
    try:
        made = allocations.open_try(user, wargame_id, version.number, held_alone)
    except AlreadyOpen as already:
        return state(kept_alive(already.held)), False
    return state(kept_alive(made)), True


def read_range(wargame_id: str) -> dict[str, Any]:
    stored.stored_wargame(wargame_id)
    held = open_one(wargame_id) or last_one(wargame_id)
    if held is None:
        raise errors.NotFound(code="not_found", path="range")
    if held.closed is None and still_open(held) and not allocations.ready(held):
        kept_alive(held)
    held.refresh_from_db()
    return state(held)


def close_range(wargame_id: str) -> None:
    stored.stored_wargame(wargame_id)
    held = open_one(wargame_id)
    if held is None:
        raise errors.NotFound(code="not_found", path="range")
    allocations.close_allocation(held)
    detection_only_on.discard(held.pk)


def ready_range(wargame_id: str) -> Allocation:
    stored.stored_wargame(wargame_id)
    held = open_one(wargame_id)
    if held is None:
        raise errors.NotFound(code="not_found", path="range")
    if not still_open(held):
        raise errors.Conflict(code="allocation_closed")
    if not allocations.ready(held):
        raise errors.Unavailable(code="range_unavailable", message="the range is still building")
    return held


@contextmanager
def trying_alone(held: Allocation) -> Iterator[None]:
    with trying_guard:
        if held.pk in trying_on:
            raise errors.Conflict(code="try_running", path="range")
        trying_on.add(held.pk)
    try:
        yield
    finally:
        trying_on.discard(held.pk)


def entry_given(given: object, document: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    asked = given if isinstance(given, Mapping) else {}
    kind, entry = asked.get("kind"), asked.get("entry")
    found = stored.shown_errors(tried_errors(kind, entry, document))
    if found:
        raise errors.Invalid(errors=found)
    return kind, {"name": TRIED_NAME, **entry}


def tried(wargame_id: str, given: object) -> dict[str, Any]:
    held = ready_range(wargame_id)
    built_on, latest = versions(held)
    if outdated(built_on, latest):
        raise errors.Conflict(code="range_outdated", path="range",
                              params={"version": built_on.number, "latest": latest.number})
    version = latest or built_on
    kind, entry = entry_given(given, version.document)
    declared = declared_version(version)
    with trying_alone(held), allocations.keeping_open(held):
        kept_alive(held)
        try:
            if held.pk not in detection_only_on:
                defence.detection_only(held)
                detection_only_on.add(held.pk)
            return {"kind": kind, "version": version.number,
                    **(attacked(held, declared, entry) if kind == ATTACK else served(held, declared, entry))}
        finally:
            kept_alive(held)


def new_marker() -> str:
    return f"try-{uuid.uuid4().hex[:12]}"


def answer_part(probed: attack.Probed) -> dict[str, Any]:
    text = probed.body if probed.request is not None else probed.output
    return {"marker": probed.marker, "status": probed.status if probed.request is not None else None,
            "body": text[:BODY_SHOWN], "truncated": len(text) > BODY_SHOWN}


def grouped(found: Iterable[Mapping[str, str]]) -> list[dict[str, Any]]:
    counted = Counter((one["engine"], one["rule"], one["signature"]) for one in found)
    return [{"engine": engine, "signature": signature, "rule": rule, "count": count}
            for (engine, rule, signature), count in sorted(counted.items(),
                                                           key=lambda item: (-item[1], *item[0]))]


def alerts_raised(held: Allocation, marker: str, since) -> tuple[list[dict[str, Any]], float]:
    watch = marked_alerts.Marked(held.slot, since)
    began = clock()
    seen: list[dict[str, str]] = []
    while True:
        watch.read()
        found = watch.of(marker)
        waited = clock() - began
        both = {one["engine"] for one in found} >= set(ENGINES)
        if waited >= ALERTS_WAIT_SECONDS or (both and found == seen):
            return grouped(found), round(waited, 1)
        seen = found
        pause(ALERTS_EVERY_SECONDS)


def served(held: Allocation, declared: catalog.Wargame, entry: dict[str, Any]) -> dict[str, Any]:
    since = timezone.now()
    probed = attack.fire_benign_probe(held, {"hosts": list(declared.hosts)}, entry, new_marker())
    raised, waited = alerts_raised(held, probed.marker, since)
    return {**answer_part(probed), "answered": benign_answered(entry, probed.status, probed.body),
            "alerts": raised, "alerts_waited_seconds": waited, "lost": [], "already_lost": [], "judge_error": ""}


def named(declared: catalog.Wargame, keys) -> list[dict[str, str]]:
    return [{"key": tier.key, "name": tier.name} for tier in declared.objectives if tier.key in keys]


def checked_lost(declared: catalog.Wargame, reach) -> list[str] | None:
    if referee.CHECK not in declared.judge_files:
        return None
    return referee.lost_now(checks.objectives_of(declared), reach)


def reset_values(declared: catalog.Wargame, reach) -> dict[str, str]:
    if referee.RESET not in declared.judge_files or not any(
            tier.rule.get("judge") in VALUE_JUDGES for tier in declared.objectives):
        return {}
    return dict(referee.ground_truth({"judge_files": [referee.RESET]}, reach,
                                     checks.objectives_of(declared))["values"])


def attacked(held: Allocation, declared: catalog.Wargame, entry: dict[str, Any]) -> dict[str, Any]:
    reach = checks.reacher(held)
    judge_error = ""
    try:
        values = reset_values(declared, reach)
        before = checked_lost(declared, reach)
    except FAILURES as failed:
        values, before, judge_error = {}, None, checks.said(failed)
    since = timezone.now()
    probed = attack.fire_probe(held, {"hosts": list(declared.hosts)}, entry, new_marker())
    raised, waited = alerts_raised(held, probed.marker, since)
    text = probed.body or probed.output
    taken = {tier.key for tier in declared.objectives
             if tier.rule.get("judge") in VALUE_JUDGES and values and referee.takes(tier.rule, text, values)}
    after: list[str] = []
    if before is not None:
        try:
            after = checked_lost(declared, reach) or []
        except FAILURES as failed:
            judge_error = checks.said(failed)
    return {**answer_part(probed), "answered": None, "alerts": raised, "alerts_waited_seconds": waited,
            "lost": named(declared, taken | (set(after) - set(before or ()))),
            "already_lost": named(declared, set(before or ())), "judge_error": judge_error}
