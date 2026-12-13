from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Hashable

from django.conf import settings
from django.db import connection

from sandbox import notices as wire
from training.attack import actions as attack
from training.attack import origins
from training.defence import rules as defence
from training.models import Round
from training.round import deadlines, lifecycle

TRAILING_SECONDS = 1.0
SNAPSHOTS = "snapshots"

logger = logging.getLogger(__name__)


class Coalesced:
    def __init__(self):
        self.lock = threading.Lock()
        self.running: set[Hashable] = set()
        self.queued: set[Hashable] = set()

    def run(self, key: tuple, work: Callable[[], None]) -> None:
        with self.lock:
            if key in self.running:
                self.queued.add(key)
                return
            self.running.add(key)
        if not settings.READ_IN_BACKGROUND:
            self.drained(key, work)
            return
        threading.Thread(target=self.apart, args=(key, work), name=f"notice-{key[0]}-{key[1]}", daemon=True).start()

    def apart(self, key: tuple, work: Callable[[], None]) -> None:
        try:
            self.drained(key, work)
        finally:
            connection.close()

    def drained(self, key: tuple, work: Callable[[], None]) -> None:
        while True:
            try:
                work()
            except Exception:
                logger.exception("slot %s: the work of its %s notice failed", *key)
            with self.lock:
                if key not in self.queued:
                    self.running.discard(key)
                    return
                self.queued.discard(key)


jobs = Coalesced()
listener: wire.Listener | None = None


def running_round(slot: int) -> Round | None:
    return (Round.objects.select_related("allocation")
            .filter(phase=lifecycle.RUNNING, allocation__slot=slot, allocation__closed=None).order_by("-pk").first())


def waf_reloaded(found: Round) -> None:
    with defence.engine_held(found, defence.ENGINE_WAF):
        defence.record_waf_terminal_reload(found)


def ids_reloaded(found: Round) -> None:
    with defence.engine_held(found, defence.ENGINE_IDS):
        defence.record_ids_terminal_reload(found)


def snapshots_read(found: Round) -> None:
    waf_reloaded(found)
    ids_reloaded(found)


def runs_ended(found: Round) -> None:
    attack.finished_runs(found)
    lifecycle.observed_if_checked(found)


ON_ROUND = {
    wire.WAF_RELOAD: lambda found: waf_reloaded(found),
    wire.IDS_RELOAD: lambda found: ids_reloaded(found),
    wire.WAF_FLOOR: lambda found: defence.answer_waf_reload(found),
    wire.EDGE_LOADED: lambda found: origins.keep_edge(found),
    wire.RUN_EXITED: lambda found: runs_ended(found),
    wire.REQUEST_DONE: lambda found: lifecycle.observed_if_checked(found),
    SNAPSHOTS: lambda found: snapshots_read(found),
}


def on_round(slot: int, kind: str) -> None:
    found = running_round(slot)
    if found is not None:
        ON_ROUND[kind](found)


def slot_work(slot: int, kind: str) -> None:
    if kind in (wire.READY, wire.FAILED):
        deadlines.advance_refill(slot)
    else:
        on_round(slot, kind)


def handled(notice: wire.Notice) -> None:
    if notice.kind == wire.READY:
        deadlines.slot_said_ready(notice.slot, notice.role)
    jobs.run((notice.slot, notice.kind), lambda: slot_work(notice.slot, notice.kind))
    jobs.run((notice.slot, SNAPSHOTS), lambda: on_round(notice.slot, SNAPSHOTS))


def heard(notice: wire.Notice) -> None:
    if notice.kind != wire.REQUEST_DONE:
        handled(notice)
        return
    key = ("notice", notice.slot, notice.kind)
    if deadlines.timers.armed_at(key) is None:
        deadlines.timers.arm(key, deadlines.timers.now() + TRAILING_SECONDS, lambda: handled(notice))


def hear() -> None:
    global listener
    try:
        listener = wire.hearing(heard)
    except OSError:
        logger.exception("the boxes' notices cannot be heard on port %s", wire.PORT)
