from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from cr import errors
from cr.config import check_range
from domain.round_rules import Phase
from sandbox import substrate
from sandbox import service as sandbox
from training.content import problems as content
from training.content import wargames
from training.defence import rules as defence
from training.models import Allocation, Round, Wargame
from training.round import deadlines
from training.round import lifecycle

ROUND = "round"
CHECK = "check"
TRY = "try"
ENDED = Phase.ENDED.value
BUILD_FAILED = "range_build_failed"

logger = logging.getLogger(__name__)
choosing = sandbox.Choosing()
filling = sandbox.Choosing()
filling_here = threading.local()
kept_open: set[int] = set()


def idle(ready_now: bool = True) -> timedelta:
    return timedelta(minutes=settings.ALLOCATION_IDLE_MINUTES if ready_now else settings.BUILDING_IDLE_MINUTES)


def held_slots() -> set[int]:
    return set(Allocation.objects.filter(closed=None).exclude(slot=None).values_list("slot", flat=True))


def already_held(user, wargame_id: str) -> Allocation | None:
    if getattr(user, "is_staff", False):
        return None
    held = held_open(user)
    if not held:
        return None
    same = next((one for one in held if one.wargame_id == wargame_id), None)
    if same is None:
        raise errors.Conflict(code="range_held", params={"allocation": held[0].pk, "wargame": held[0].wargame_id})
    return same


def open_allocation(user, wargame_id: str, purpose: str = ROUND) -> Allocation:
    return opened_or_held(user, wargame_id, purpose, keep_held=False)[0]


def opened_or_held(user, wargame_id: str, purpose: str = ROUND, keep_held: bool = True) -> tuple[Allocation, bool]:
    if wargame_id not in content.wargame_ids():
        raise content.wargame_refusal(wargame_id)
    return opened(user, wargame_id, purpose, wargame_id, keep_held, content.wargame_held_until_commit)


def open_check(user, wargame_id: str, number: int, held_until_commit: Callable[[str], None],
               settles_after: timedelta) -> Allocation:
    return opened(user, wargame_id, CHECK, check_range(wargame_id, number), False, held_until_commit, number,
                  settles_after)[0]


def open_try(user, wargame_id: str, number: int, held_until_commit: Callable[[str], None]) -> Allocation:
    return opened(user, wargame_id, TRY, check_range(wargame_id, number), False, held_until_commit, number)[0]


def opened(user, wargame_id: str, purpose: str, built_as: str, keep_held: bool,
           held_until_commit: Callable[[str], None], checked_version: int | None = None,
           settles_after: timedelta | None = None) -> tuple[Allocation, bool]:
    expire()
    with choosing:
        if keep_held and (held := already_held(user, wargame_id)) is not None:
            return held, False
    for rereads_left in range(sandbox.ROOM_REREADS, -1, -1):
        looked = sandbox.seen(substrate.whole_range(), built_as, held_slots())
        with choosing:
            if keep_held and (held := already_held(user, wargame_id)) is not None:
                return held, False
            try:
                chosen = sandbox.opening(looked, built_as, held_slots(), take_others=purpose == ROUND)
            except sandbox.RoomUnread:
                if rereads_left:
                    continue
                raise sandbox.unavailable() from None
            begun = sandbox.begin_build(chosen.slot, built_as) if chosen.build else None
            try:
                with transaction.atomic():
                    held_until_commit(wargame_id)
                    made = Allocation.objects.create(wargame_id=wargame_id, purpose=purpose, slot=chosen.slot,
                                                     opened_by=user if getattr(user, "pk", None) else None,
                                                     expires_at=timezone.now() + idle(sandbox.slot_ready(chosen.slot)),
                                                     browse_marker=uuid.uuid4().hex, checked_version=checked_version)
            except BaseException:
                sandbox.unbegin_build(begun)
                raise
        break
    deadlines.allocation_opened(made, settles_after)
    if checked_version is not None:
        content.forget_wargames()
    if chosen.build:
        try:
            sandbox.build(chosen, built_as)
        except errors.DomainError:
            close_allocation(made, "allocation_expired", closed_reason=BUILD_FAILED)
            raise
        finally:
            deadlines.follow_slot(chosen.slot)
    refill_soon()
    return made, True


def held_open(user) -> list[Allocation]:
    if not getattr(user, "pk", None):
        return []
    return list(Allocation.objects.select_related("wargame").filter(
        opened_by=user, closed=None, purpose=ROUND, expires_at__gte=timezone.now()).order_by("pk"))


def allocation(allocation_id: int) -> Allocation:
    found = Allocation.objects.filter(pk=allocation_id).first()
    if found is None:
        raise errors.NotFound(code="unknown_allocation")
    return found


def ready(held: Allocation) -> bool:
    return held.closed is None and sandbox.slot_ready(held.slot)


def changed(allocation_id: int) -> None:
    deadlines.allocation_changed(allocation_id)


def heartbeat(held: Allocation) -> Allocation:
    if held.closed is not None or close_if_expired(held):
        raise errors.Conflict(code="allocation_closed")
    held.expires_at = max(held.expires_at, timezone.now() + idle(ready(held)))
    held.save(update_fields=["expires_at"])
    return held


def wait_until_ready(held: Allocation, wait: Callable[[int, int, float], object] | None = None,
                     clock: Callable[[], float] = time.monotonic) -> None:
    waited = wait or deadlines.wait_for_slot
    deadline = clock() + sandbox.build_wait()
    while True:
        seen = deadlines.slot_generation(held.slot)
        held.refresh_from_db()
        failure = sandbox.build_failure(held.slot) if held.closed is None else None
        if close_if_failed(held):
            raise errors.Unavailable(code="range_unavailable",
                                     message=f"the range did not build: {failure or held.closed_reason}")
        if held.closed is not None:
            raise errors.Conflict(code="allocation_closed")
        if ready(held):
            return
        if clock() >= deadline:
            raise errors.Unavailable(code="range_unavailable", message="the range was not ready in time")
        waited(held.slot, seen, deadline - clock())


@contextmanager
def keeping_open(held: Allocation):
    kept_open.add(held.pk)
    try:
        yield
    finally:
        kept_open.discard(held.pk)
        deadlines.kept_open_left(held.pk)


def close_allocation(held: Allocation, reason: str = "ended_by_operator", by=None, behind: bool = False,
                     closed_reason: str = "", rebuild: bool = True) -> Allocation:
    for found in Round.objects.filter(allocation=held).exclude(phase=ENDED):
        lifecycle.close_once_ended(found, reason, by)
    with choosing:
        still_open = Allocation.objects.filter(pk=held.pk, closed=None).exists()
        holding = sandbox.hold_for_close(held.slot) if still_open else None
        closed = bool(Allocation.objects.filter(pk=held.pk, closed=None).update(
            closed=timezone.now(), closed_reason=closed_reason or reason))
    held.refresh_from_db()
    deadlines.allocation_closed(held, holding)
    if behind and settings.READ_IN_BACKGROUND:
        threading.Thread(target=finish_closing_behind, args=(held.pk, closed, holding, rebuild), daemon=True).start()
    else:
        finish_closing(held, closed, holding, rebuild)
    return held


def finish_closing(held: Allocation, closed: bool, holding: sandbox.Hold | None, rebuild: bool = True) -> None:
    kept = [holding]

    def still() -> None:
        kept[0] = sandbox.keep_close_hold(kept[0])

    try:
        for found in Round.objects.filter(lifecycle.reads_owed(), allocation=held):
            lifecycle.timed(found, "reading the round before its range is returned",
                            lambda one: lifecycle.end_reads(one, wait=True))
        for found in Round.objects.select_related("allocation").filter(allocation=held, phase=ENDED, judged_at=None,
                                                                         ended__isnull=False):
            lifecycle.timed(found, "waiting for the range's logs to reach the round's end before it is returned",
                            lambda one: lifecycle.wait_for_logs(one, still))
    finally:
        holding = kept[0]
        try:
            if closed:
                defence.scratch_let_go(held.pk)
                while_filling(lambda: sandbox.return_slot(holding, held.range_wargame, held_slots(),
                                                          written_unless_held, rebuild))
            elif holding is not None:
                sandbox.let_go_of_close_hold(holding)
        finally:
            if holding is not None:
                deadlines.follow_slot(holding.slot)
            if closed and rebuild:
                refill_soon()


def finish_closing_behind(allocation_id: int, closed: bool, holding: sandbox.Hold | None,
                          rebuild: bool = True) -> None:
    try:
        finish_closing(Allocation.objects.get(pk=allocation_id), closed, holding, rebuild)
    except Exception:
        logger.exception("allocation %s: finishing the return failed", allocation_id)
    finally:
        connection.close()


def expire(at: datetime | None = None) -> list[int]:
    due = list(Allocation.objects.filter(closed=None, expires_at__lt=at or timezone.now()).exclude(pk__in=kept_open))
    for held in due:
        close_allocation(held, "allocation_expired", behind=True)
    return [held.pk for held in due] + close_failed_builds()


def close_if_failed(held: Allocation) -> bool:
    if held.closed is not None or sandbox.build_failure(held.slot) is None:
        return False
    logger.warning("allocation %s: the range of slot %s did not build: %s", held.pk, held.slot,
                   sandbox.build_failure(held.slot))
    close_allocation(held, "allocation_expired", closed_reason=BUILD_FAILED)
    return True


def close_failed_builds() -> list[int]:
    return [held.pk for held in Allocation.objects.filter(closed=None).exclude(slot=None).exclude(
        pk__in=kept_open).exclude(purpose=CHECK, expires_at__gte=timezone.now()) if close_if_failed(held)]


def close_if_expired(held: Allocation) -> bool:
    if held.closed is not None or held.expires_at >= timezone.now() or held.pk in kept_open:
        return False
    close_allocation(held, "allocation_expired", behind=True)
    return True


def holders() -> dict[int, sandbox.Holder]:
    held = Allocation.objects.filter(closed=None).exclude(slot=None)
    return {slot: sandbox.Holder(*held_by) for slot, *held_by in
            held.values_list("slot", "pk", "opened_by__username", "expires_at")}


def slots() -> list[sandbox.SlotLine]:
    return sandbox.slots(holders())


def written_unless_held(number: int, write: Callable[[], bool]) -> bool:
    with choosing:
        return number not in held_slots() and write()


def take_over_closes() -> list[int]:
    taken = while_filling(lambda: sandbox.take_over_closes(held_slots(), written_unless_held))
    for number in taken:
        deadlines.follow_slot(number)
    return taken


def while_filling(work: Callable[[], object]) -> object:
    if getattr(filling_here, "held", False):
        return work()
    with filling:
        filling_here.held = True
        try:
            return work()
        finally:
            filling_here.held = False


def fill_pool() -> list[sandbox.SlotLine]:
    if getattr(filling_here, "held", False):
        filling_here.again = True
        return slots()
    try:
        while_filling(filled_again)
    finally:
        deadlines.follow_slot_builds()
    return slots()


def filled_again() -> None:
    while True:
        filling_here.again = False
        sandbox.fill_pool(held_slots(), written_unless_held)
        if not filling_here.again:
            return


def fill_pool_asked() -> list[sandbox.SlotLine]:
    sandbox.let_pool_fill()
    return fill_pool()


def refill_soon() -> None:
    deadlines.fill_soon()


def places() -> sandbox.Places:
    return sandbox.places(wargames.kept_ready())


def within_the_slots(wargame_id: str) -> None:
    found = Wargame.objects.filter(pk=wargame_id).first()
    if found is None or not found.ready_ranges:
        return
    try:
        most = sandbox.places(0).most_kept_ready
    except Exception:
        logger.exception("%s passed its first check and its ready count was kept, since the slots could not be read",
                         wargame_id)
        return
    room = max(0, most - wargames.kept_ready(leaving=wargame_id))
    if found.ready_ranges > room:
        Wargame.objects.filter(pk=wargame_id).update(ready_ranges=room)
        wargames.forget()


def keep_ready(wargame_id: str, count: int) -> sandbox.Places:
    found = wargames.stored_wargame(wargame_id)
    most = sandbox.places(0).most_kept_ready
    if count > found.ready_ranges and wargames.kept_ready(leaving=found.pk) + count > most:
        raise errors.Invalid(code="ready_ranges_over_slots", path="count", params={"most": most})
    Wargame.objects.filter(pk=found.pk).update(ready_ranges=count)
    sandbox.let_pool_fill()
    refill_soon()
    return places()


def empty_pool(by=None) -> list[sandbox.Removed]:
    while_filling(sandbox.hold_pool_empty)
    for held in Allocation.objects.filter(closed=None).exclude(slot=None).order_by("pk"):
        close_allocation(held, by=by, behind=True, rebuild=False)
    return sandbox.empty_pool()
