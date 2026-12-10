from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from domain.scoring.objectives import Attempt

BY_ANSWER = "answer"
BY_ACTION = "action"
BY_SUBMISSION = "submission"
BY_CHECK = "check"
TIMED_BY = (BY_ANSWER, BY_ACTION, BY_SUBMISSION, BY_CHECK)


@dataclass(frozen=True)
class Answer:
    marker: str | None
    ended_at: datetime
    holds: frozenset[str]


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
            return Fall(answer.ended_at, BY_ANSWER, answer.marker)
    if credited is not None:
        return Fall(min(credited.ended_at, submitted_at), BY_ACTION, credited.marker)
    return Fall(submitted_at, BY_SUBMISSION)
