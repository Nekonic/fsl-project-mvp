from __future__ import annotations

from collections.abc import Sequence

from django.db import IntegrityError, transaction

from domain import round_rules
from domain.round_rules import CUSTOMER_DENIED, CUSTOMER_REFUSED, HUMAN, MISTAKES_ALLOWED, REPLAY_REFUSED, Phase
from domain.traffic import readable_path
from domain.types import ENGINE_WAF
from telemetry import events as log
from training.models import Mistake, Player, Round, RuleSet

DEFENCE = "defence"
TERMINAL = "terminal"
COUNTED_KINDS = (CUSTOMER_DENIED, REPLAY_REFUSED)


def benign_cases_given(found: Round) -> bool:
    return bool((found.snapshot.get("round") or {}).get("benign_cases"))


def counted_for(found: Round) -> bool:
    return bool(found.matchup) and round_rules.mistakes_counted(found.matchup) and benign_cases_given(found)


def in_play(found: Round, version: RuleSet) -> bool:
    ended = found.ended or found.ends_at
    return (found.started is not None and version.took_effect >= found.started
            and (ended is None or version.took_effect <= ended))


def checked_in_play(found: Round, version: RuleSet) -> bool:
    return (version.engine == ENGINE_WAF and version.source == TERMINAL and found.judged_at is None
            and benign_cases_given(found) and in_play(found, version))


def counts(found: Round, version: RuleSet, player: Player | None) -> bool:
    return (player is not None and player.client == HUMAN and counted_for(found) and checked_in_play(found, version))


def count_of(found: Round) -> int:
    return Mistake.objects.filter(round=found, side=DEFENCE).count()


def kinds_of(one: Mistake) -> list[str]:
    if one.kind == CUSTOMER_REFUSED:
        return [CUSTOMER_REFUSED]
    return list(round_rules.mistake_kinds(one.cases, one.addresses))


def made(found: Round) -> list[dict]:
    if found.phase != Phase.ENDED.value:
        return []
    return [{"kind": one.kind, "engine": one.engine, "at": one.at, "kinds": kinds_of(one),
             "addresses": list(one.addresses),
             "requests": [case["request"] for case in one.cases if case.get("request")]}
            for one in Mistake.objects.filter(round=found, side=DEFENCE)]


def summary(found: Round) -> dict:
    return {
        "counted": counted_for(found), "allowed": MISTAKES_ALLOWED,
        "left": round_rules.mistakes_left(count_of(found)),
        "made": [{**one, "requests": [readable_path(request) for request in one["requests"]]} for one in made(found)],
    }


def failed_versions(found: Round) -> set[int]:
    return set(Mistake.objects.filter(round=found, side=DEFENCE, engine=ENGINE_WAF, kind__in=COUNTED_KINDS)
               .values_list("version", flat=True))


def merged(held: Mistake, addresses: Sequence[str], cases: Sequence[dict]) -> Mistake:
    held.addresses = sorted(set(held.addresses) | set(addresses))
    held.cases = held.cases + [case for case in cases if case["case"] not in {one["case"] for one in held.cases}]
    held.save(update_fields=["addresses", "cases"])
    return held


def counted(found: Round, version: RuleSet, addresses: Sequence[str] = (),
            cases: Sequence[dict] = ()) -> tuple[Mistake | None, bool]:
    for _ in range(2):
        try:
            with transaction.atomic():
                Round.objects.select_for_update().filter(pk=found.pk).first()
                held = (Mistake.objects.select_for_update()
                        .filter(round=found, side=DEFENCE, engine=ENGINE_WAF, version=version.version).first())
                if held is not None:
                    return merged(held, addresses, cases), False
                if count_of(found) >= MISTAKES_ALLOWED:
                    return None, False
                made = Mistake.objects.create(
                    round=found, side=DEFENCE, kind=CUSTOMER_DENIED if addresses else REPLAY_REFUSED, engine=ENGINE_WAF,
                    version=version.version, sha=version.sha, addresses=sorted(addresses), cases=list(cases),
                    at=version.took_effect)
        except IntegrityError:
            continue
        told(found, made)
        return made, True
    return None, False


def told(found: Round, made: Mistake) -> None:
    left = round_rules.mistakes_left(count_of(found))
    log.append(found.pk, "defence.mistake", {"mistake": made.kind, "mistakes": kinds_of(made), "engine": made.engine,
                                             "version": made.version, "count": MISTAKES_ALLOWED - left, "left": left},
               player_side=DEFENCE)
