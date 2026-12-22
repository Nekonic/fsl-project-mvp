from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from domain.types import ActionRecord
from testing import factories
from training.content import problems as content
from training.models import Allocation, Round, Player

ATTACKER_IP = "198.51.100.9"


def problem(wargame: str = "w1", objectives: Sequence[str] = ()):
    document = factories.round_problem()
    document["problem"]["wargame"] = wargame
    found = content.save_document(document)
    found.objectives_kept = tuple(objectives)
    return found


def opened(found_problem, *, opened_by=None, phase: str = "running", started: datetime | None = None,
           ended: datetime | None = None) -> Round:
    now = datetime.now(timezone.utc)
    snapshot = content.snapshot(found_problem)
    if kept := getattr(found_problem, "objectives_kept", ()):
        snapshot["objectives"] = [tier for tier in snapshot["objectives"] if tier["key"] in kept]
    allocation = Allocation.objects.create(wargame_id=found_problem.wargame_id, purpose="round", slot=1,
                                 opened_by=opened_by, expires_at=now + timedelta(hours=1),
                                 browse_marker=uuid.uuid4().hex)
    return Round.objects.create(allocation=allocation, problem=found_problem,
                                matchup=snapshot["round"]["matchups"][0], phase=phase, snapshot=snapshot,
                                started=started or now, ended=ended)


def playing(found: Round, side: str, user=None, bot_name: str = "") -> Player:
    return Player.objects.create(round=found, side=side, client="human" if user else "bot", user=user,
                               bot_name=bot_name)


def action(marker: str, at: datetime, *, malicious: bool | None = None, kind: str = "request",
           case_id: str | None = None, expect: str | None = None, source_ip: str = ATTACKER_IP,
           seconds: float = 1.0) -> ActionRecord:
    return ActionRecord(action_id=marker, kind=kind, marker=marker, correlation="marker", source_ip=source_ip,
                        started_at=at, ended_at=at + timedelta(seconds=seconds), case_id=case_id,
                        malicious=malicious, expect=expect)


def case(marker: str, at: datetime, *, malicious: bool, expect: str | None = None, **given) -> ActionRecord:
    return action(marker, at, malicious=malicious, kind="case", case_id=marker, expect=expect, **given)
