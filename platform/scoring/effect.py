from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from cr.errors import Unavailable
from scoring.loot import run_judge, tail

CHECK = "/opt/range/check"


class StateUnavailable(Unavailable):
    code = "ground_truth_unavailable"


@dataclass(frozen=True)
class Lost:
    objective: str
    at: datetime
    evidence: str


def zoned(given) -> datetime | None:
    if not isinstance(given, str):
        return None
    try:
        at = datetime.fromisoformat(given)
    except ValueError:
        return None
    return at if at.utcoffset() is not None else None


def lost_entry(entry, known: Collection[str], ran) -> Lost:
    if not isinstance(entry, dict) or not isinstance(entry.get("objective"), str) or not isinstance(
            entry.get("evidence"), str):
        raise StateUnavailable(f'{CHECK} printed a loss that is no {{"objective", "at", "evidence"}}: {tail(ran)}')
    if entry["objective"] not in known:
        raise StateUnavailable(f"{CHECK} printed {entry['objective']!r}, which no objective names: {tail(ran)}")
    at = zoned(entry.get("at"))
    if at is None:
        raise StateUnavailable(f"{CHECK} printed {entry.get('at')!r} for {entry['objective']!r}, "
                               f"which is no ISO 8601 time with its zone: {tail(ran)}")
    return Lost(objective=entry["objective"], at=at, evidence=entry["evidence"])


def lost(inside, known: Collection[str]) -> list[Lost]:
    body, ran = run_judge(CHECK, inside)
    entries = body.get("lost") if isinstance(body, dict) else None
    if not isinstance(entries, list):
        raise StateUnavailable(f'{CHECK} printed no {{"lost": [...]}}: {tail(ran)}')
    first: dict[str, Lost] = {}
    for one in (lost_entry(entry, known, ran) for entry in entries):
        if one.objective not in first or one.at < first[one.objective].at:
            first[one.objective] = one
    return sorted(first.values(), key=lambda one: one.at)
