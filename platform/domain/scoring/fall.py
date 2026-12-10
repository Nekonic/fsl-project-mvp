from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from domain.scoring.objectives import Attempt
from domain.types import ActionRecord

BY_ANSWER = "answer"
BY_ACTION = "action"
BY_SUBMISSION = "submission"
BY_CHECK = "check"
TIMED_BY = (BY_ANSWER, BY_ACTION, BY_SUBMISSION, BY_CHECK)
REFUSED_STATUSES = frozenset({403, 429, 503})


@dataclass(frozen=True)
class Answer:
    marker: str | None
    ended_at: datetime
    holds: frozenset[str]
    going: bool = False


@dataclass(frozen=True)
class Fall:
    at: datetime
    by: str
    marker: str | None = None


def encodings(value: str) -> set[str]:
    escaped = json.dumps(value)[1:-1]
    return {value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value), escaped,
            escaped.replace("/", "\\/")} - {""}


def values_held(text: str, values: Mapping[str, str]) -> frozenset[str]:
    if not text:
        return frozenset()
    return frozenset(name for name, value in values.items()
                     if isinstance(value, str) and value and any(one in text for one in encodings(value)))


def fall_of(takes: Callable[[frozenset[str]], bool], submitted: frozenset[str], answers: Sequence[Answer],
            submitted_at: datetime, credited: Attempt | None = None) -> Fall:
    held: set[str] = set()
    for answer in sorted((one for one in answers if one.ended_at <= submitted_at), key=lambda one: one.ended_at):
        brought = answer.holds & submitted
        held |= brought
        if brought and takes(frozenset(held)):
            return Fall(answer.ended_at, BY_SUBMISSION if answer.going else BY_ANSWER, answer.marker)
    if credited is not None:
        return Fall(min(credited.ended_at, submitted_at), BY_ACTION, credited.marker)
    return Fall(submitted_at, BY_SUBMISSION)


def answered_until(action: ActionRecord, at: datetime, running: bool = False) -> datetime | None:
    if action.sent:
        let_through = [one.ended for one in action.sent if one.status not in REFUSED_STATUSES and one.ended <= at]
        return max(let_through, default=None)
    if action.status in REFUSED_STATUSES:
        return None
    return at if running else min(action.ended_at, at)


def capped(answer: Answer, action: ActionRecord | None, at: datetime) -> Answer:
    if action is None or not action.sent:
        return answer
    until = answered_until(action, at)
    if until is None:
        return answer
    return Answer(answer.marker, min(answer.ended_at, until), answer.holds)
