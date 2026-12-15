from __future__ import annotations

import threading
from dataclasses import dataclass, field
from functools import partial

from django.db import transaction

from telemetry.models import Event

ATTACK = "attack"
DEFENCE = "defence"
STAFF = "staff"
OPERATOR = "operator"
SIDES = frozenset({ATTACK, DEFENCE})

BOTH = frozenset({ATTACK, DEFENCE, STAFF, OPERATOR})
ATTACK_SIDE = frozenset({ATTACK, STAFF})
DEFENCE_SIDE = frozenset({DEFENCE, STAFF})

TEXT = (str,)
NUMBER = (int,)
FLAG = (bool,)
MAYBE_TEXT = (str, type(None))
MAYBE_NUMBER = (int, type(None))
TEXTS = (list,)


@dataclass(frozen=True)
class Kind:
    fields: dict[str, tuple[type, ...]]
    visible_to: frozenset[str]
    staff_fields: dict[str, tuple[type, ...]] = field(default_factory=dict)
    optional: dict[str, tuple[type, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Viewer:
    sides: frozenset[str] = frozenset()
    staff: bool = False
    operator: bool = False

    @property
    def audiences(self) -> frozenset[str]:
        return self.sides | ({STAFF} if self.staff else set()) | ({OPERATOR} if self.operator else set())


KINDS: dict[str, Kind] = {
    "round.starting": Kind({"started": TEXT}, BOTH),
    "round.started": Kind({"ends_at": MAYBE_TEXT}, BOTH),
    "round.ending": Kind({"reason": TEXT}, BOTH),
    "round.ended": Kind({"reason": TEXT}, BOTH),
    "round.judged": Kind({}, BOTH, staff_fields={"logs_caught_up": FLAG}),
    "player.joined": Kind({"side": TEXT, "client": TEXT}, BOTH),
    "player.bot_run": Kind({"side": TEXT, "status": TEXT}, BOTH),
    "action.sent": Kind({"action": NUMBER, "kind": TEXT, "status": MAYBE_NUMBER}, ATTACK_SIDE),
    "tool.started": Kind({"run": NUMBER, "tool": TEXT}, ATTACK_SIDE, optional={"args": TEXTS}),
    "tool.ended": Kind({"run": NUMBER, "exit_code": MAYBE_NUMBER, "stopped_by": MAYBE_TEXT}, ATTACK_SIDE),
    "command.run": Kind({"command": TEXT}, ATTACK_SIDE, optional={"ran_at": TEXT, "session": TEXT, "typed": TEXT,
                                                                   "line": TEXT, "whole": TEXT}),
    "commands.stopped": Kind({"since": TEXT, "until": MAYBE_TEXT}, ATTACK_SIDE),
    "commands.unmarked": Kind({"since": TEXT, "session": TEXT}, ATTACK_SIDE),
    "origin.spent": Kind({"ip": TEXT, "by": TEXT, "spent_at": MAYBE_TEXT}, ATTACK_SIDE),
    "origin.switched": Kind({"ip": TEXT}, ATTACK_SIDE, optional={"by": TEXT}),
    "origin.refused": Kind({"ip": TEXT, "by": TEXT}, DEFENCE_SIDE),
    "origins.spent": Kind({}, ATTACK_SIDE),
    "mission.done": Kind({"key": TEXT}, ATTACK_SIDE),
    "loot.refused": Kind({"reason": TEXT, "matched": NUMBER}, ATTACK_SIDE, optional={"wrong": TEXTS}),
    "alert.seen": Kind({"alert": NUMBER, "engine": TEXT, "signature": TEXT}, DEFENCE_SIDE),
    "rule.applied": Kind({"engine": TEXT, "version": NUMBER, "source": TEXT}, DEFENCE_SIDE,
                         optional={"live_at": TEXT}),
    "rule.refused": Kind({"engine": TEXT, "version": NUMBER, "message": TEXT}, DEFENCE_SIDE),
    "rule.rolled_back": Kind({"engine": TEXT, "version": NUMBER, "back_to": NUMBER, "head": NUMBER}, DEFENCE_SIDE),
    "objective.lost": Kind({"key": TEXT, "name": TEXT}, BOTH, staff_fields={"attributed_marker": MAYBE_TEXT},
                           optional={"penalty": FLAG}),
    "defence.mistake": Kind({"mistake": TEXT, "engine": TEXT, "count": NUMBER, "left": NUMBER},
                            DEFENCE_SIDE, optional={"mistakes": TEXTS, "version": NUMBER}),
}


def visible_kinds(viewer: Viewer) -> list[str]:
    return sorted(name for name, kind in KINDS.items() if kind.visible_to & viewer.audiences)


def matches(value: object, types: tuple[type, ...]) -> bool:
    if isinstance(value, bool) and bool not in types:
        return False
    return isinstance(value, types)


def malformed(name: str, body: dict) -> list[str]:
    kind = KINDS[name]
    allowed = {**kind.fields, **kind.optional, **kind.staff_fields}
    problems = [f"missing {key}" for key in kind.fields if key not in body]
    problems += [f"unknown {key}" for key in body if key not in allowed]
    problems += [f"{key} is {type(value).__name__}" for key, value in body.items()
                 if key in allowed and not matches(value, allowed[key])]
    return problems


def shown_body(name: str, body: dict, viewer: Viewer) -> dict:
    if viewer.staff:
        return dict(body)
    return {key: value for key, value in body.items() if key not in KINDS[name].staff_fields}


PAGE = 200



@dataclass(frozen=True)
class Page:
    events: list[dict]
    next: int
    more: bool = False


def checked(round_id: int, kind: str, body: dict | None = None, player_side: str | None = None) -> Event:
    if kind not in KINDS:
        raise LookupError(f"no event kind {kind!r}")
    if player_side is not None and player_side not in SIDES:
        raise TypeError(f"player_side {player_side!r} is not a side")
    given = dict(body or {})
    problems = malformed(kind, given)
    if problems:
        raise TypeError(f"{kind} body: {', '.join(problems)}")
    return Event(round_id=round_id, kind=kind, player_side=player_side, body=given)


changes_held = threading.Lock()
changes: dict[int, threading.Condition] = {}
generations: dict[int, int] = {}


def change_of(round_id: int) -> threading.Condition:
    with changes_held:
        return changes.setdefault(round_id, threading.Condition())


def generation(round_id: int) -> int:
    with change_of(round_id):
        return generations.get(round_id, 0)


def tell(round_id: int) -> None:
    changed = change_of(round_id)
    with changed:
        generations[round_id] = generations.get(round_id, 0) + 1
        changed.notify_all()


def wait_for_change(round_id: int, seen: int, seconds: float) -> bool:
    changed = change_of(round_id)
    with changed:
        return changed.wait_for(lambda: generations.get(round_id, 0) != seen, max(0.0, seconds))


def told_once_committed(round_id: int) -> None:
    transaction.on_commit(partial(tell, round_id))


def append(round_id: int, kind: str, body: dict | None = None, player_side: str | None = None) -> Event:
    made = checked(round_id, kind, body, player_side)
    made.save()
    told_once_committed(round_id)
    return made


def append_all(round_id: int, kind: str, bodies: list[dict], player_side: str | None = None) -> list[Event]:
    made = [checked(round_id, kind, body, player_side) for body in bodies]
    if not made:
        return []
    kept = Event.objects.bulk_create(made)
    told_once_committed(round_id)
    return kept


def last_body(round_id: int, kind: str) -> dict | None:
    return (Event.objects.filter(round_id=round_id, kind=kind).order_by("-id")
            .values_list("body", flat=True).first())


def forget(round_ids: list[int]) -> int:
    deleted, _ = Event.objects.filter(round_id__in=list(round_ids)).delete()
    with changes_held:
        for round_id in round_ids:
            changes.pop(round_id, None)
            generations.pop(round_id, None)
    return deleted


def shown(event: Event, viewer: Viewer) -> dict:
    return {"id": event.id, "kind": event.kind, "at": event.at, "player_side": event.player_side,
            "body": shown_body(event.kind, event.body, viewer)}


def newest_seen(round_id: int, cursor: int, viewer: Viewer) -> int | None:
    return (Event.objects.filter(round_id=round_id, id__gt=cursor, kind__in=visible_kinds(viewer)).order_by("-id")
            .values_list("id", flat=True).first())


def newest(round_id: int, cursor: int, viewer: Viewer) -> Page:
    return Page(events=[], next=newest_seen(round_id, cursor, viewer) or cursor)


def after(round_id: int, cursor: int, viewer: Viewer, limit: int = PAGE, kinds: frozenset[str] | None = None) -> Page:
    wanted = visible_kinds(viewer) if kinds is None else sorted(frozenset(visible_kinds(viewer)) & kinds)
    if kinds is None:
        found = list(Event.objects.filter(round_id=round_id, id__gt=cursor, kind__in=wanted).order_by("id")[:limit + 1])
        held = found[:limit]
        return Page(events=[shown(event, viewer) for event in held], next=held[-1].id if held else cursor,
                    more=len(found) > limit)
    last_seen = newest_seen(round_id, cursor, viewer)
    if last_seen is None:
        return Page(events=[], next=cursor)
    found = list(Event.objects.filter(round_id=round_id, id__gt=cursor, id__lte=last_seen, kind__in=wanted)
                 .order_by("id")[:limit + 1])
    held = found[:limit]
    more = len(found) > limit
    return Page(events=[shown(event, viewer) for event in held], next=held[-1].id if more else last_seen, more=more)


def every(round_id: int, viewer: Viewer, kinds: frozenset[str]) -> list[dict]:
    wanted = sorted(frozenset(visible_kinds(viewer)) & kinds)
    return [shown(event, viewer) for event in Event.objects.filter(round_id=round_id, kind__in=wanted).order_by("id")]
