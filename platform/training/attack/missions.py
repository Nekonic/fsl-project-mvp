from __future__ import annotations

from domain import missions as rules
from domain.missions import MissionLine, Missions, ObjectiveMark, Trail
from scoring import losses as referee
from telemetry import events as log
from telemetry import edge_log
from telemetry.models import Event
from training.attack.tools import NEVER_RAN
from training.models import Action, Round, ToolRun

DONE = "mission.done"
COMMAND_RUN = "command.run"
LOOT_REFUSED = "loot.refused"


def steps(found: Round) -> tuple[rules.Step, ...]:
    return rules.steps_of(found.snapshot.get("missions") or [])


def own_steps(found: Round) -> bool:
    return rules.own_steps((found.snapshot.get("round") or {}).get("missions"))


def marks(found: Round) -> tuple[ObjectiveMark, ...]:
    return tuple(ObjectiveMark(key=one.key, name=one.name, fell=one.state == referee.LOST and not one.penalty)
                 for one in referee.objectives(found))


def noted(found: Round) -> frozenset[str]:
    return frozenset(str(body.get("key")) for body in
                     Event.objects.filter(round_id=found.pk, kind=DONE).values_list("body", flat=True))


def lines(found: Round) -> tuple[MissionLine, ...]:
    return rules.lines(found.matchup, Missions(steps=steps(found), objectives=marks(found), own_steps=own_steps(found)), noted(found))


def logged_paths(found: Round) -> tuple[str, ...]:
    unmarked, marked = edge_log.logged_requests(found)
    return tuple(request.path for request in unmarked) + tuple(
        request.path for sent in marked.values() for request in sent)


def loot_sent(found: Round) -> bool:
    if Event.objects.filter(round_id=found.pk, kind=LOOT_REFUSED).exists():
        return True
    taken = referee.loot_keys(found)
    return referee.takes_loot(found) and any(
        one.state == referee.LOST and not one.penalty and one.key in taken for one in referee.objectives(found))


def trail(found: Round, pending: tuple[rules.Step, ...]) -> Trail:
    kinds = {step.check.kind for step in pending}
    sent = Action.objects.filter(round=found)
    return Trail(
        paths=(tuple(path for path in sent.values_list("meta__path", flat=True) if isinstance(path, str))
               + logged_paths(found)) if rules.REQUEST in kinds else (),
        commands=tuple(str(body.get("command", "")) for body in Event.objects.filter(
            round_id=found.pk, kind=COMMAND_RUN).values_list("body", flat=True)) if rules.COMMAND in kinds else (),
        tools=tuple(ToolRun.objects.filter(action__round=found).exclude(exit_code__in=NEVER_RAN)
                    .values_list("tool", flat=True)) if rules.COMMAND in kinds else (),
        loot_sent=loot_sent(found) if rules.LOOT in kinds else False,
    )


def note_done(found: Round) -> int:
    if not rules.shows_steps(found.matchup, own_steps(found)) or found.started is None:
        return 0
    already = noted(found)
    pending = tuple(step for step in steps(found) if step.key not in already)
    if not pending:
        return 0
    fresh = sorted(rules.steps_done(pending, trail(found, pending)))
    for key in fresh:
        log.append(found.pk, DONE, {"key": key}, player_side="attack")
    return len(fresh)
