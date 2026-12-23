from __future__ import annotations

from collections import defaultdict

from django.db import transaction
from django.db.models import Q

from cr import errors
from domain.round_rules import BOT
from telemetry import alerts
from telemetry import events as log
from telemetry.models import Event
from training.content import wargames
from training.models import Allocation, Player, Problem, Round, RoundRecord, Wargame, WargameVersion


def rounds_of(found: Wargame):
    return Round.objects.filter(Q(allocation__wargame=found) | Q(problem__wargame=found))


def records_of(found: Wargame):
    return RoundRecord.objects.filter(Q(wargame=found) | Q(problem__wargame=found))


def seat(side: str, user, name: str) -> str:
    return f"{side} {name or 'no name'}" + ("" if user is not None else " (account deleted)")


def learner_seats(found: Wargame) -> dict[int, list[str]]:
    seats: dict[int, list[str]] = defaultdict(list)
    for player in Player.objects.filter(round__in=rounds_of(found)).select_related("user").order_by("round_id", "side"):
        if player.client == BOT or (player.user is None and not player.username) or (
                player.user is not None and player.user.is_staff):
            continue
        seats[player.round_id].append(seat(player.side, player.user, player.seated_username or ""))
    for record in records_of(found).select_related("attack_user", "defence_user"):
        for side, user, name in (("attack", record.attack_user, record.attack_username),
                                 ("defence", record.defence_user, record.defence_username)):
            if (user is None and not name) or (user is not None and user.is_staff):
                continue
            shown = seat(side, user, name)
            if shown not in seats[record.round_number]:
                seats[record.round_number].append(shown)
    return {number: seats[number] for number in sorted(seats)}


def open_allocations(found: Wargame) -> list[str]:
    return [f"allocation {held.pk} ({held.purpose}, slot {held.slot})"
            for held in Allocation.objects.filter(wargame=found, closed=None).order_by("pk")]


def running_checks(found: Wargame) -> list[str]:
    return [f"the check of version {version.number} is running"
            for version in wargames.checks_running(found.pk).order_by("number")]


def refusal(found: Wargame) -> errors.Conflict | None:
    held = open_allocations(found) or running_checks(found)
    if held:
        return errors.Conflict(code="in_use", path="allocations", params={"allocations": held})
    seats = learner_seats(found)
    if seats:
        return errors.Conflict(code="in_use", path="rounds", params={
            "rounds": [f"round {number}: {', '.join(shown)}" for number, shown in seats.items()]})
    return None


def remove(wargame_id: str) -> dict[str, int]:
    with transaction.atomic():
        found = Wargame.objects.select_for_update().filter(pk=wargame_id).first()
        if found is None:
            raise errors.NotFound(code="not_found", path="wargame", params={"wargame": wargame_id})
        refused = refusal(found)
        if refused is not None:
            raise refused
        round_ids = list(rounds_of(found).values_list("pk", flat=True))
        records = records_of(found)
        counted = {
            "versions": WargameVersion.objects.filter(wargame=found).count(),
            "problems": Problem.objects.filter(wargame=found).count(),
            "allocations": Allocation.objects.filter(wargame=found).count(),
            "rounds": len(set(round_ids) | set(records.values_list("round_number", flat=True))),
            "round records": records.count(),
            "events": Event.objects.filter(round_id__in=round_ids).count(),
        }
        log.forget(round_ids)
        alerts.forget(round_ids)
        records.delete()
        Round.objects.filter(pk__in=round_ids).delete()
        Allocation.objects.filter(wargame=found).delete()
        Problem.objects.filter(wargame=found).delete()
        found.delete()
    wargames.probes_cleared(wargame_id)
    wargames.forget()
    return counted
