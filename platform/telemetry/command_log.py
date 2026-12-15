from __future__ import annotations

from datetime import datetime, timedelta

from cr.config import configured
from telemetry import elastic

SETTLE = timedelta(seconds=elastic.SETTLE_SECONDS)
LOOKBACK = timedelta(minutes=10)


def relayed_since(slot: int, since: datetime) -> bool:
    cfg = configured().elastic
    return elastic.logged_since(cfg.url, cfg.commands_of(slot), since, modules=(elastic.AUDIT_MODULE,))


def records(slot: int, since: datetime, until: datetime) -> list[str]:
    cfg = configured().elastic
    return [found["record"] for found in elastic.audit_records(cfg.url, cfg.commands_of(slot), since - LOOKBACK, until)]
