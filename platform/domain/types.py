from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

CORRELATION_MARKER = "marker"
CORRELATION_WINDOW = "window"
CORRELATION_STRATEGIES = (CORRELATION_MARKER, CORRELATION_WINDOW)

ACTION_CASE = "case"
ACTION_ORIGIN_REQUEST = "origin_request"
ACTION_KINDS = ("request", "tool", "command", "case", "site")

ENGINE_IDS = "ids"
ENGINE_WAF = "waf"
ENGINES = (ENGINE_IDS, ENGINE_WAF)

RESPONSE_ORIGIN = "origin"
RESPONSE_VERSION = "version"
SPENT_BY_DENY = "deny"
REFUSED_STATUSES = frozenset({403, 429, 503})


@dataclass(frozen=True)
class SentRequest:
    key: str
    ip: str | None
    started: datetime
    ended: datetime
    path: str | None = None
    marker: str | None = None
    status: int | None = None


@dataclass(frozen=True)
class CaseRecord:
    case_id: str
    name: str
    malicious: bool | None
    correlation: str
    marker: str | None
    source_ip: str | None
    started_at: datetime
    ended_at: datetime
    expect: str | None = None
    path: str | None = None
    requests: int = 1
    sent: tuple[SentRequest, ...] = ()
    refused: bool = False

    @property
    def declared(self) -> bool:
        return self.malicious is not None


@dataclass(frozen=True)
class ActionRecord:
    action_id: str
    kind: str
    marker: str
    correlation: str
    source_ip: str | None
    started_at: datetime
    ended_at: datetime
    case_id: str | None = None
    malicious: bool | None = None
    expect: str | None = None
    method: str | None = None
    path: str | None = None
    status: int | None = None
    requests: int = 1
    logged_at: datetime | None = None
    took: float = 0.0
    sent: tuple[SentRequest, ...] = ()

    @property
    def logged_order(self) -> datetime:
        return self.logged_at or self.ended_at

    @property
    def sent_at(self) -> datetime:
        return self.logged_at - timedelta(seconds=self.took) if self.logged_at else self.started_at

    @property
    def refused(self) -> bool:
        if self.sent:
            return all(one.status in REFUSED_STATUSES for one in self.sent)
        return self.status in REFUSED_STATUSES

    def as_case(self) -> CaseRecord:
        return CaseRecord(
            case_id=self.case_id or self.action_id,
            name=self.case_id or self.kind,
            malicious=self.malicious if self.kind == ACTION_CASE else None,
            correlation=self.correlation,
            marker=self.marker,
            source_ip=self.source_ip,
            started_at=self.started_at,
            ended_at=self.ended_at,
            expect=self.expect,
            path=self.path if self.kind == ACTION_ORIGIN_REQUEST else None,
            requests=self.requests,
            sent=self.sent or ((self.as_sent(),) if self.kind == ACTION_ORIGIN_REQUEST else ()),
            refused=self.refused,
        )

    def as_sent(self) -> SentRequest:
        return SentRequest(key=self.marker, ip=self.source_ip, started=self.sent_at, ended=self.logged_order,
                           path=self.path if self.kind == ACTION_ORIGIN_REQUEST else None,
                           marker=None if self.kind == ACTION_ORIGIN_REQUEST else self.marker)


@dataclass(frozen=True)
class DetectionRecord:
    detection_id: str
    timestamp: datetime
    src_ip: str | None
    marker: str | None
    engine: str = ""
    rule: str = ""
    signature: str = ""
    uri: str = ""
    blocked: bool = False


@dataclass(frozen=True)
class ResponseRecord:
    at: datetime
    kind: str
    source_ip: str | None = None
    replayed: frozenset[str] = frozenset()
    refused: frozenset[str] = frozenset()
    version: int | None = None
    by: str | None = None
    denies: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ObjectiveRecord:
    key: str
    name: str
    achieved_at: datetime | None = None
    earliest: datetime | None = None
    latest: datetime | None = None
    by_loot: bool = False
    penalty: bool = False
    cases: tuple[str, ...] = ()
    timed_marker: str | None = None

    @property
    def lost(self) -> bool:
        return self.achieved_at is not None


@dataclass(frozen=True)
class CaseMatch:
    case_id: str
    name: str
    malicious: bool | None
    detection_ids: tuple[str, ...]
    detected: bool

    @property
    def declared(self) -> bool:
        return self.malicious is not None


@dataclass(frozen=True)
class CorrelationResult:
    matches: tuple[CaseMatch, ...]


@dataclass(frozen=True)
class FieldError:
    path: str
    code: str
    params: tuple[tuple[str, object], ...] = ()
