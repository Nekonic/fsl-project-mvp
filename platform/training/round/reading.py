import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.db.models import Q
from django.utils import timezone

from training.models import Allocation, Round
from training.round import allocation as allocations
from training.round import lifecycle, records, retention

_reading: set[tuple[int | None, int | None]] = set()
_reading_lock = threading.Lock()
SPEND_EVERY_SECONDS = 1.0
SPEND_WAIT_SECONDS = 2.0
_spending: set[int] = set()
_spent: dict[int, threading.Event] = {}
_spend_read_at: dict[int, float] = {}
_judge_timed: set[int] = set()
START_ABANDONED = timedelta(minutes=15)


def catch_up(request, waits_for_spend: bool = True) -> None:
    found = getattr(request, "round", None)
    held = getattr(request, "allocation", None) or (found.allocation if found is not None else None)
    if found is not None:
        judge_on_time(found)
    if settings.READ_IN_BACKGROUND:
        spending = read_behind(found.pk if found is not None else None, held.pk if held is not None else None)
        if spending is not None and waits_for_spend:
            spending.wait(SPEND_WAIT_SECONDS)
        return
    read_now(found, held)


def give_back_abandoned_starts() -> list[int]:
    now, given_back = timezone.now(), []
    for found in Round.objects.filter(phase=lifecycle.STARTING):
        since = lifecycle.starting_since(found)
        if since is None or now - since < START_ABANDONED:
            continue
        if Round.objects.filter(pk=found.pk, phase=lifecycle.STARTING).update(
                phase=lifecycle.CREATED, started=None, ends_at=None):
            lifecycle.logger.warning("round %s was still starting %s after its press; it is back to created",
                                     found.pk, now - since)
            given_back.append(found.pk)
    return given_back


def read_every_round() -> None:
    give_back_abandoned_starts()
    owed = Round.objects.select_related("allocation").filter(
        Q(phase=lifecycle.RUNNING) | Q(phase=lifecycle.ENDED, judged_at=None))
    for found in owed:
        if settings.READ_IN_BACKGROUND:
            read_behind(found.pk, None)
        else:
            read_now(found, found.allocation)
    allocations.expire()
    retention.prune()


def read_now(found, held) -> None:
    if found is not None:
        lifecycle.catch_up(found)
    elif held is not None:
        for running in held.rounds.filter(phase=lifecycle.RUNNING):
            lifecycle.catch_up(running)
    if held is not None:
        allocations.close_if_expired(held)
    if found is not None:
        found.refresh_from_db()
        found.allocation.refresh_from_db()
        records.keep_when_due(found)


def read_behind(round_id: int | None, allocation_id: int | None) -> threading.Event | None:
    spending = spend_behind(round_id) if round_id is not None else None
    key = (round_id, allocation_id)
    with _reading_lock:
        if key in _reading:
            return spending
        _reading.add(key)
    threading.Thread(target=read_apart, args=(key,), daemon=True).start()
    return spending


def read_apart(key: tuple[int | None, int | None]) -> None:
    round_id, allocation_id = key
    try:
        found = Round.objects.select_related("allocation").filter(pk=round_id).first() if round_id else None
        held = found.allocation if found is not None else (
            Allocation.objects.filter(pk=allocation_id).first() if allocation_id else None)
        read_now(found, held)
        if found is not None:
            records.work_out_ahead(found)
    except Exception:
        lifecycle.logger.exception("reading behind round %s, allocation %s failed", round_id, allocation_id)
    finally:
        with _reading_lock:
            _reading.discard(key)
        connection.close()


def spend_behind(round_id: int) -> threading.Event | None:
    now = time.monotonic()
    with _reading_lock:
        if round_id in _spending:
            return _spent.get(round_id)
        if now - _spend_read_at.get(round_id, -SPEND_EVERY_SECONDS) < SPEND_EVERY_SECONDS:
            return None
        _spending.add(round_id)
        _spend_read_at[round_id] = now
        spent = _spent[round_id] = threading.Event()
    threading.Thread(target=spend_apart, args=(round_id,), daemon=True).start()
    return spent


def spend_apart(round_id: int) -> None:
    try:
        found = Round.objects.select_related("allocation").filter(pk=round_id).first()
        if found is not None:
            lifecycle.spend_now(found)
            spent_now(round_id)
            lifecycle.observe_now(found)
            lifecycle.reload_now(found)
    except Exception:
        lifecycle.logger.exception("spending the origins of round %s apart failed", round_id)
    finally:
        with _reading_lock:
            _spending.discard(round_id)
            done = _spent.pop(round_id, None)
        if done is not None:
            done.set()
        connection.close()


def spent_now(round_id: int) -> None:
    with _reading_lock:
        done = _spent.get(round_id)
    if done is not None:
        done.set()


def judge_on_time(found) -> None:
    if found.phase != lifecycle.ENDED or found.ended is None or found.judged_at is not None:
        return
    with _reading_lock:
        if found.pk in _judge_timed:
            return
        _judge_timed.add(found.pk)
    left = max((found.ended + lifecycle.judge_after() - timezone.now()).total_seconds(), 0.0)
    timer = threading.Timer(left, judge_apart, args=(found.pk,))
    timer.daemon = True
    timer.start()


def judge_apart(round_id: int) -> None:
    try:
        found = Round.objects.select_related("allocation").filter(pk=round_id).first()
        if found is not None and lifecycle.judge_late(found):
            records.keep_when_due(found)
            records.work_out_ahead(found)
    except Exception:
        lifecycle.logger.exception("judging round %s apart failed", round_id)
    finally:
        with _reading_lock:
            _judge_timed.discard(round_id)
        connection.close()
