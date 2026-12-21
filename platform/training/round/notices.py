from __future__ import annotations

import logging
import time

from domain.types import ENGINE_IDS
from sandbox import notices as wire
from telemetry import events as log
from training.attack import actions as attack
from training.attack import origins
from training.defence import rules as defence
from training.models import Round
from training.round import deadlines, lifecycle, reloads

TRAILING_SECONDS = 1.0
SNAPSHOTS = "snapshots"

logger = logging.getLogger(__name__)
jobs = deadlines.Coalesced("notice")
listener: wire.Listener | None = None


def running_round(slot: int) -> Round | None:
    return (Round.objects.select_related("allocation")
            .filter(phase=lifecycle.RUNNING, allocation__slot=slot, allocation__closed=None).order_by("-pk").first())


def ids_reloaded(found: Round) -> None:
    with defence.engine_held(found, ENGINE_IDS):
        defence.record_ids_terminal_reload(found)


def snapshots_read(found: Round) -> None:
    reloads.waf_reloaded(found)
    ids_reloaded(found)


def runs_ended(found: Round) -> None:
    attack.finished_runs(found)
    lifecycle.observed_if_checked(found)


def requests_done(found: Round) -> None:
    lifecycle.observed_if_checked(found)
    log.tell(found.pk)


ON_ROUND = {
    wire.WAF_RELOAD: lambda found: reloads.waf_reloaded(found),
    wire.IDS_RELOAD: lambda found: ids_reloaded(found),
    wire.WAF_FLOOR: lambda found: defence.answer_waf_reload(found),
    wire.EDGE_LOADED: lambda found: origins.keep_edge(found),
    wire.RUN_EXITED: lambda found: runs_ended(found),
    wire.REQUEST_DONE: lambda found: requests_done(found),
    SNAPSHOTS: lambda found: snapshots_read(found),
}


def on_round(slot: int, kind: str) -> None:
    found = running_round(slot)
    if found is not None:
        ON_ROUND[kind](found)


def slot_work(slot: int, kind: str) -> None:
    if kind in (wire.READY, wire.FAILED):
        deadlines.advance_slot_build(slot)
    else:
        on_round(slot, kind)


def handled(notice: wire.Notice) -> None:
    if notice.kind in (wire.READY, wire.FAILED):
        if notice.stamped is None:
            logger.info("slot %s: the %s said %s", notice.slot, notice.role, notice.kind)
        else:
            logger.info("slot %s: the %s said %s, %.2f s after its box stamped it", notice.slot, notice.role,
                        notice.kind, time.time() - notice.stamped)
    if notice.kind == wire.READY:
        deadlines.slot_said_ready(notice.slot, notice.role)
    jobs.run((notice.slot, notice.kind), lambda: slot_work(notice.slot, notice.kind))
    jobs.run((notice.slot, SNAPSHOTS), lambda: on_round(notice.slot, SNAPSHOTS))


def heard(notice: wire.Notice) -> None:
    if notice.kind != wire.REQUEST_DONE:
        handled(notice)
        return
    key = (deadlines.NOTICE, notice.slot, notice.kind)
    if deadlines.timers.armed_at(key) is None:
        deadlines.arm(key, deadlines.timers.now() + TRAILING_SECONDS)


def trailing(slot: int, kind: str) -> None:
    handled(wire.Notice(role="", slot=slot, kind=kind))


def hear() -> None:
    global listener
    try:
        listener = wire.hearing(heard)
    except OSError:
        logger.exception("the boxes' notices cannot be heard on port %s", wire.PORT)


deadlines.handles(deadlines.NOTICE, lambda slot, kind: trailing(slot, kind))
