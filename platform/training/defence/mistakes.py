from __future__ import annotations

from collections.abc import Mapping

from django.db import IntegrityError, transaction
from django.utils import timezone

from domain import round_rules
from domain.round_rules import HUMAN, MISTAKES_ALLOWED
from domain.types import ENGINE_IDS
from telemetry import events as log
from training.models import Mistake, Player, Round, RuleTest

DEFENCE = "defence"


def counted_for(found: Round) -> bool:
    return bool(found.matchup) and round_rules.mistakes_counted(found.matchup)


def count_of(found: Round) -> int:
    return Mistake.objects.filter(round=found, side=DEFENCE).count()


def summary(found: Round, titles: Mapping[str, str]) -> dict:
    made = list(Mistake.objects.filter(round=found, side=DEFENCE))
    return {
        "counted": counted_for(found), "allowed": MISTAKES_ALLOWED,
        "left": round_rules.mistakes_left(len(made)),
        "made": [{"kind": one.kind, "engine": one.engine, "test": one.test_id, "at": one.at,
                  "kinds": list(round_rules.mistake_kinds(one.cases, one.addresses)),
                  "cases": [{"case": case, "title": titles.get(case, case)} for case in one.cases],
                  "addresses": list(one.addresses)} for one in made],
    }


def counted(found: Round, player: Player | None, test: RuleTest) -> dict | None:
    if (player is None or player.client != HUMAN or not counted_for(found) or not found.counts_play
            or test.engine == ENGINE_IDS):
        return None
    result = test.result or {}
    kinds = list(round_rules.mistake_kinds(result.get("failed_benign"), result.get("denied_customers")))
    if not kinds:
        return None
    try:
        with transaction.atomic():
            Mistake.objects.create(round=found, side=DEFENCE, kind=kinds[0], engine=test.engine, sha=test.sha, test=test,
                                   cases=list(result.get("failed_benign") or []),
                                   addresses=list(result.get("denied_customers") or []), at=timezone.now())
    except IntegrityError:
        return {"kinds": kinds, "counted": False, "left": round_rules.mistakes_left(count_of(found))}
    left = round_rules.mistakes_left(count_of(found))
    log.append(found.pk, "defence.mistake", {"mistake": kinds[0], "mistakes": kinds, "engine": test.engine, "test": test.pk,
                                             "count": MISTAKES_ALLOWED - left, "left": left}, player_side=DEFENCE)
    return {"kinds": kinds, "counted": True, "left": left}
