from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from datetime import datetime

from django.db import IntegrityError, transaction

from domain import round_rules
from domain.round_rules import CUSTOMER_REFUSED, HUMAN, MISTAKES_ALLOWED, Phase
from domain.types import ENGINE_WAF
from telemetry import events as log
from telemetry import waf_log
from training.models import Mistake, Player, Round, RuleSet

DEFENCE = "defence"
SETUP = "setup"

_read_until: dict[tuple[int, str], str] = {}
_read_lock = threading.Lock()


def counted_for(found: Round) -> bool:
    return bool(found.matchup) and round_rules.mistakes_counted(found.matchup)


def count_of(found: Round) -> int:
    return Mistake.objects.filter(round=found, side=DEFENCE).count()


def kinds_of(one: Mistake) -> list[str]:
    if one.kind == CUSTOMER_REFUSED:
        return [CUSTOMER_REFUSED]
    return list(round_rules.mistake_kinds(one.cases, one.addresses))


def summary(found: Round, titles: Mapping[str, str]) -> dict:
    made = list(Mistake.objects.filter(round=found, side=DEFENCE))
    shown = made if found.phase == Phase.ENDED.value else []
    return {
        "counted": counted_for(found), "allowed": MISTAKES_ALLOWED,
        "left": round_rules.mistakes_left(len(made)),
        "made": [{"kind": one.kind, "engine": one.engine, "test": one.test_id, "at": one.at,
                  "kinds": kinds_of(one),
                  "cases": [{"case": case, "title": titles.get(case, case)} for case in one.cases],
                  "addresses": list(one.addresses)} for one in shown],
    }


def live_version(versions: Sequence[RuleSet], at: datetime) -> RuleSet | None:
    live = None
    for version in versions:
        if version.took_effect <= at:
            live = version
    return live


def unread_refusals(found: Round, addresses: Sequence[str]) -> list[waf_log.CustomerRefusal]:
    key = (found.pk, found.started.isoformat())
    with _read_lock:
        since = _read_until.get(key) or found.started.isoformat()
    refused, moved = waf_log.customer_refusals(found, addresses, since)
    with _read_lock:
        _read_until[key] = moved
    return refused


def customer_refusals(found: Round, player: Player | None, addresses: Sequence[str]) -> list[dict]:
    if player is None or player.client != HUMAN or not addresses or found.started is None:
        return []
    refused = unread_refusals(found, addresses)
    if not refused:
        return []
    versions = list(RuleSet.objects.filter(round=found, engine=ENGINE_WAF).order_by("version"))
    by_version: dict[int, tuple[RuleSet, list[waf_log.CustomerRefusal]]] = {}
    for one in refused:
        if one.at < found.started or (found.ended is not None and one.at > found.ended):
            continue
        version = live_version(versions, one.at)
        if version is None or version.source == SETUP:
            continue
        by_version.setdefault(version.pk, (version, []))[1].append(one)
    return [shown for version, seen in by_version.values() if (shown := counted(found, version, seen))]


def counted(found: Round, version: RuleSet, seen: Sequence[waf_log.CustomerRefusal]) -> dict | None:
    if count_of(found) >= MISTAKES_ALLOWED:
        return None
    addresses = sorted({one.ip for one in seen})
    try:
        with transaction.atomic():
            Mistake.objects.create(round=found, side=DEFENCE, kind=CUSTOMER_REFUSED, engine=ENGINE_WAF,
                                   sha=version.sha, test=None, cases=[], addresses=addresses,
                                   at=min(one.at for one in seen))
    except IntegrityError:
        return None
    left = round_rules.mistakes_left(count_of(found))
    log.append(found.pk, "defence.mistake", {"mistake": CUSTOMER_REFUSED, "mistakes": [CUSTOMER_REFUSED],
                                             "engine": ENGINE_WAF, "test": None, "version": version.version,
                                             "count": MISTAKES_ALLOWED - left, "left": left}, player_side=DEFENCE)
    return {"version": version.version, "addresses": addresses, "left": left}
