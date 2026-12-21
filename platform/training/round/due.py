from __future__ import annotations

import logging
import threading
from datetime import timedelta

from django.db import connection

from sandbox import slot_builds
from sandbox import service as sandbox
from sandbox.runner import RangeUnavailable
from training.content import checks
from training.models import Allocation, BotRun, Round
from training.round import allocation as allocations
from training.round import bot_runs, deadlines, lifecycle, records, retention
from training.traffic import customers

logger = logging.getLogger(__name__)


def stored_round(round_id: int) -> Round | None:
    return Round.objects.select_related("allocation").filter(pk=round_id).first()


def end_at_limit(round_id: int) -> None:
    found = stored_round(round_id)
    if found is None or found.phase != lifecycle.RUNNING or found.ends_at is None:
        return
    if found.ends_at > deadlines.now():
        deadlines.arm_round_end(found)
        return
    still_running(lifecycle.end_if_due(found, at=found.ends_at))


def pass_benign(round_id: int) -> None:
    found = stored_round(round_id)
    if found is None or found.phase != lifecycle.RUNNING or lifecycle.is_ending(found):
        return
    passed_at = deadlines.now()
    customers.catch_up(found, passed_at)
    found = lifecycle.end_if_due(found)
    if found.phase == lifecycle.RUNNING and not lifecycle.is_ending(found):
        deadlines.arm_benign_pass(found, max(customers.next_pass_at(found), passed_at + customers.pass_interval()))


def judge_when_due(round_id: int) -> None:
    found = stored_round(round_id)
    if found is None or found.ended is None or found.judged_at is not None or found.ending_since is not None:
        return
    if found.ended + deadlines.judge_after() > deadlines.now():
        deadlines.arm_judge(found)
        return
    caught_up = lifecycle.logs_caught_up(found)
    if not caught_up and not lifecycle.judge_wait_over(found, deadlines.now()):
        deadlines.arm_judge(found, deadlines.now() + lifecycle.LOGS_POLL)
        return
    if lifecycle.judge_late(found, deadlines.now(), logs_caught_up=caught_up):
        records.keep_when_due(found)
        records.work_out_ahead(found)
        return
    held = stored_round(round_id)
    if held is None or held.judged_at is not None or held.ending_since is not None:
        return
    deadlines.arm_judge(held, held.reading_since + lifecycle.READ_ABANDONED if held.reading_since is not None
                        else deadlines.now() + lifecycle.LOGS_POLL)


def give_back_abandoned_starts() -> None:
    lifecycle.give_back_abandoned_starts(deadlines.now())


def expire_when_due(allocation_id: int) -> None:
    held = Allocation.objects.filter(pk=allocation_id).first()
    if held is None or held.closed is not None or held.pk in allocations.kept_open:
        return
    if held.expires_at > deadlines.now():
        deadlines.arm_expiry(held)
        return
    allocations.close_allocation(held, "allocation_expired")


def prune_due() -> None:
    retention.prune(deadlines.now())
    left = Allocation.objects.exclude(closed=None).order_by("closed").values_list("closed", flat=True).first()
    if left is not None:
        deadlines.arm_retention(max(left + deadlines.retained_for(), deadlines.now() + timedelta(minutes=1)))


def take_over_closes() -> None:
    allocations.take_over_closes()
    deadlines.follow_slot_builds()


def arm_check(held: Allocation) -> None:
    if held.purpose == allocations.CHECK:
        deadlines.arm_check(held.pk, (held.closed or held.expires_at) + checks.CLOSE_GRACE)


def settle_check(allocation_id: int) -> None:
    checks.settle(deadlines.now())
    held = Allocation.objects.filter(pk=allocation_id).first()
    if held is not None and held.pk not in allocations.kept_open and checks.still_running(held.pk):
        arm_check(held)


def stepped_and_told(number: int) -> None:
    deadlines.timers.cancel(deadlines.slot_build_timer(number))
    try:
        stepped(number)
    finally:
        deadlines.slot_changed(number)


def stepped(number: int) -> None:
    wait, began = (deadlines.TARGET_WAIT_SECONDS if deadlines.all_said_ready(number) else 0.0,
                   deadlines.timers.now())
    logger.info("slot %s: a step starts, %s, holding up to %.0f s on the target", number,
                deadlines.build_shown(slot_builds.standing(sandbox.store(), number)), wait)
    try:
        done = sandbox.advance_slot(number, wait)
    except Exception:
        logger.exception("advancing the build of slot %s failed after %.2f s", number,
                         deadlines.timers.now() - began)
        done = slot_builds.standing(sandbox.store(), number)
        if done.running or done.state == slot_builds.DELETING:
            deadlines.arm_step(done, deadlines.timers.now() + deadlines.BUILD_FOLLOW_SECONDS, deadlines.timers.now())
        return
    logger.info("slot %s: the step ended after %.2f s, %s", number, deadlines.timers.now() - began,
                deadlines.build_shown(done))
    if done.state == slot_builds.FAILED:
        allocations.close_failed_builds()
    deadlines.followed(done)
    if done.state == slot_builds.IDLE:
        deadlines.fill_soon()


def filled() -> None:
    try:
        allocations.fill_pool()
    except RangeUnavailable as unreached:
        logger.warning("the pool fill did not reach the cloud: %s", unreached)


def pool_checked() -> None:
    try:
        filled()
    finally:
        deadlines.arm_pool_check()


def advance_owed() -> None:
    for owed in slot_builds.owed(sandbox.store(), deadlines.timers.now):
        deadlines.advance_slot_build(owed.slot)


def guarded(what: str, work) -> None:
    try:
        work()
    except Exception:
        logger.exception("the startup sweep: %s failed", what)


def arm_from_store() -> None:
    lifecycle.logs_unseen()
    guarded("giving back the abandoned starts", lifecycle.give_back_abandoned_starts)
    for found in Round.objects.select_related("allocation").filter(phase=lifecycle.STARTING):
        since = lifecycle.starting_since(found)
        if since is not None:
            deadlines.arm_start_abandoned(found, since + lifecycle.START_ABANDONED)
    for found in Round.objects.select_related("allocation").filter(phase=lifecycle.RUNNING):
        guarded(f"arming round {found.pk}", lambda found=found: arm_running(found))
    for found in Round.objects.select_related("allocation").filter(lifecycle.reads_owed()):
        guarded(f"reading round {found.pk} after its end",
                lambda found=found: lifecycle.apart(found, "reading the round after its end",
                                                    lambda one: lifecycle.end_reads(one, wait=True)))
    for found in Round.objects.select_related("allocation").filter(phase=lifecycle.ENDED, judged_at=None,
                                                                    ending_since=None):
        deadlines.arm_judge(found)
    for held in Allocation.objects.filter(closed=None):
        deadlines.allocation_opened(held)
        arm_check(held)
    for held in Allocation.objects.exclude(closed=None):
        deadlines.allocation_closed(held, None)
        arm_check(held)
    guarded("arming the bot closings", lambda: deadlines.arm_bot_closings(
        BotRun.objects.filter(status=bot_runs.FINISHED, finished__gt=deadlines.now() - bot_runs.CLOSING_WAIT)))
    guarded("settling the checks", lambda: checks.settle(deadlines.now()))
    guarded("marking the builds whose ready notices a restart may have lost", deadlines.mark_notices_missed)
    guarded("following the slot builds", deadlines.follow_slot_builds)
    guarded("advancing the owed slot builds", advance_owed)
    guarded("handing out the site certificate", sandbox.hand_out_certificate)
    guarded("filling the pool", deadlines.fill_soon)
    deadlines.arm_pool_check()


def arm_running(found: Round) -> None:
    if found.ending_since is not None and not still_running(lifecycle.take_over_end(found)):
        return
    deadlines.arm_round_end(found)
    deadlines.arm_benign_pass(found)
    lifecycle.apart(found, "reading the round at startup", lifecycle.read_at_startup)


def still_running(taken: Round) -> bool:
    if taken.phase != lifecycle.RUNNING:
        return False
    if lifecycle.is_ending(taken):
        deadlines.arm_end_left(taken, taken.ending_since + lifecycle.END_ABANDONED)
        return False
    return True


def end_left(round_id: int) -> None:
    found = stored_round(round_id)
    if found is not None and still_running(lifecycle.take_over_end(found)):
        deadlines.arm_round_end(found)
        deadlines.arm_benign_pass(found)


def start() -> None:
    deadlines.timers.start()
    threading.Thread(target=swept, name="cr-startup-sweep", daemon=True).start()


def swept() -> None:
    try:
        arm_from_store()
    except Exception:
        logger.exception("the startup sweep failed")
    finally:
        connection.close()


deadlines.handles(deadlines.ROUND_END, lambda round_id: end_at_limit(round_id))
deadlines.handles(deadlines.END_LEFT, lambda round_id: end_left(round_id))
deadlines.handles(deadlines.BENIGN_PASS, lambda round_id: pass_benign(round_id))
deadlines.handles(deadlines.JUDGE, lambda round_id: judge_when_due(round_id))
deadlines.handles(deadlines.ABANDONED_START, lambda round_id: give_back_abandoned_starts())
deadlines.handles(deadlines.EXPIRY, lambda allocation_id: expire_when_due(allocation_id))
deadlines.handles(deadlines.RETAINED, lambda: prune_due())
deadlines.handles(deadlines.CHECK_SETTLED, lambda allocation_id: settle_check(allocation_id))
deadlines.handles(deadlines.CLOSE_HOLD, lambda slot: take_over_closes())
deadlines.handles(deadlines.SLOT_STEP, lambda number: stepped_and_told(number))
deadlines.handles(deadlines.POOL_CHECKED, lambda number: pool_checked())
deadlines.handles(deadlines.POOL_FILLED, lambda: filled())
