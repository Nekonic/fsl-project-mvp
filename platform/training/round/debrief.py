from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from domain.scoring.metrics import access_refusal
from domain.types import ActionRecord, DetectionRecord
from telemetry import events as log
from training.models import Round, RuleSet
from training.round import bot_runs

WHOLE_ROUND = log.Viewer(sides=log.SIDES, staff=True)
LISTED_APART = frozenset({"action.sent", "alert.seen"})


def event_rows(found: Round) -> list[dict]:
    return [{"at": event["at"].isoformat(), "kind": event["kind"], "side": event["player_side"], "body": event["body"]}
            for event in log.every(found.pk, WHOLE_ROUND, frozenset(log.KINDS) - LISTED_APART)]


def request_rows(acted: Sequence[ActionRecord]) -> list[dict]:
    rows = []
    for action in acted:
        if action.malicious is False:
            continue
        by = {"kind": action.kind, "case": action.case_id, "marker": action.marker}
        sent = [(one.started, one) for one in action.sent] or [(action.started_at, action)]
        rows += [(at, {"at": at.isoformat(), **by, "ip": one.source_ip, "method": one.method, "path": one.path,
                       "status": one.status}) for at, one in sent]
    return [row for _, row in sorted(rows, key=lambda pair: pair[0])]


def alert_rows(seen: Sequence[DetectionRecord]) -> list[dict]:
    counted: dict[tuple, list[DetectionRecord]] = defaultdict(list)
    for one in sorted(seen, key=lambda one: one.timestamp):
        counted[(one.engine, one.rule, one.src_ip)].append(one)
    return [{"at": held[0].timestamp.isoformat(), "last_at": held[-1].timestamp.isoformat(), "engine": engine,
             "rule": rule, "ip": ip, "signature": "" if access_refusal(held[0]) else held[0].signature,
             "count": len(held), "blocked": sum(one.blocked for one in held)}
            for (engine, rule, ip), held in counted.items()]


def version_rows(found: Round) -> list[dict]:
    rows: list[tuple[datetime, dict]] = [
        (one.took_effect, {"engine": one.engine, "version": one.version, "source": one.source})
        for one in RuleSet.objects.filter(round=found)]
    return [{"at": at.isoformat(), **row} for at, row in sorted(rows, key=lambda pair: pair[0])]


def note_rows(found: Round) -> list[dict]:
    return [{"at": note.at.isoformat(), "side": note.run.player.side, "kind": note.kind, "text": note.text}
            for note in bot_runs.notes_of(found)]


def compose(found: Round, acted: Sequence[ActionRecord], seen: Sequence[DetectionRecord]) -> dict[str, Any]:
    return {"events": event_rows(found), "requests": request_rows(acted), "alerts": alert_rows(seen),
            "versions": version_rows(found), "notes": note_rows(found)}
