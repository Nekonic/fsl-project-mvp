from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Hashable
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import connection

from cr import clock, errors
from cr.changes import Changes
from sandbox import slot_builds
from sandbox import service as sandbox
from sandbox.runner import RangeUnavailable
from training.content import checks
from training.models import Allocation, BotRun, Round
from training.round import allocation as allocations
from training.round import bot_runs, lifecycle, records, retention
from training.traffic import customers

BUILD_FOLLOW_SECONDS = 5.0
READY_RETRY_SECONDS = 5.0
TARGET_POLL_SECONDS = 1.0
TARGET_WAIT_SECONDS = 30.0
GONE_POLL_SECONDS = 3.0
GONE_WAIT_SECONDS = 300.0
READY_ROLES = frozenset({"kali", "waf", "infra"})
POOL_CHECK_SECONDS = 600.0
POOL_CHECK = ("pool-check", 0)
POOL_FILL = ("pool-fill", 0)

logger = logging.getLogger(__name__)
timers = clock.Timers(after_each=lambda: connection.close())
deleting_since: dict[int, float] = {}
said_ready: dict[int, set[str]] = {}
said_held = threading.Lock()
notices_missed: set[int] = set()
range_changes = Changes()
RANGE_CHANGED = ("range",)
SLOT_BUILD = "slot-build"


class Coalesced:
    def __init__(self, name: str):
        self.name = name
        self.lock = threading.Lock()
        self.running: set[Hashable] = set()
        self.queued: set[Hashable] = set()

    def claimed(self, key: tuple) -> bool:
        with self.lock:
            if key in self.running:
                self.queued.add(key)
                return False
            self.running.add(key)
            return True

    def run_here(self, key: tuple, work: Callable[[], None]) -> None:
        if self.claimed(key):
            self.drained(key, work)

    def run(self, key: tuple, work: Callable[[], None]) -> None:
        if not self.claimed(key):
            return
        if not settings.READ_IN_BACKGROUND:
            self.drained(key, work)
            return
        try:
            threading.Thread(target=self.apart, args=(key, work), name=f"{self.name}-{key[0]}-{key[1]}",
                             daemon=True).start()
        except BaseException:
            with self.lock:
                self.running.discard(key)
                self.queued.discard(key)
            raise

    def apart(self, key: tuple, work: Callable[[], None]) -> None:
        try:
            self.drained(key, work)
        finally:
            connection.close()

    def drained(self, key: tuple, work: Callable[[], None]) -> None:
        settled = False
        try:
            while True:
                try:
                    work()
                except Exception:
                    logger.exception("%s %s %s: its work failed", self.name, *key)
                with self.lock:
                    if key not in self.queued:
                        self.running.discard(key)
                        settled = True
                        return
                    self.queued.discard(key)
        finally:
            if not settled:
                with self.lock:
                    self.running.discard(key)
                    self.queued.discard(key)


slot_steps = Coalesced("slot-build")
pool_fills = Coalesced("pool-fill")


def round_end(round_id: int) -> tuple:
    return ("round-end", round_id)


def benign_pass(round_id: int) -> tuple:
    return ("benign-pass", round_id)


def judge(round_id: int) -> tuple:
    return ("judge", round_id)


def start_abandoned(round_id: int) -> tuple:
    return ("start-abandoned", round_id)


def expiry(allocation_id: int) -> tuple:
    return ("expiry", allocation_id)


RETENTION = ("retention",)


def check_settled(allocation_id: int) -> tuple:
    return ("check", allocation_id)


def close_hold(slot: int) -> tuple:
    return ("close-hold", slot)


def slot_build_timer(slot: int) -> tuple:
    return (SLOT_BUILD, slot)


def bot_closing(run_id: int) -> tuple:
    return ("bot-closing", run_id)


def slot_changes_key(slot: int | None) -> tuple:
    return ("slot", slot)


def allocation_changes_key(allocation_id: int) -> tuple:
    return ("allocation", allocation_id)


def allocation_keys(held: Allocation) -> tuple:
    return allocation_changes_key(held.pk), slot_changes_key(held.slot)


def now() -> datetime:
    return datetime.fromtimestamp(timers.now(), UTC)


def arm_at(key: tuple, when: datetime, work) -> None:
    timers.arm(key, when.timestamp(), work)


def stored_round(round_id: int) -> Round | None:
    return Round.objects.select_related("allocation").filter(pk=round_id).first()


def round_running(found: Round) -> None:
    timers.cancel(start_abandoned(found.pk))
    arm_round_end(found)
    arm_benign_pass(found, now())


def round_ended(found: Round) -> None:
    timers.cancel(round_end(found.pk))
    timers.cancel(benign_pass(found.pk))
    timers.cancel(start_abandoned(found.pk))
    if found.ending_since is None:
        arm_judge(found)
    arm_bot_closings(bot_runs.runs_of(found))


def arm_bot_closings(runs) -> None:
    at = now()
    for run in runs:
        if bot_runs.writing(run, at):
            arm_at(bot_closing(run.pk), run.finished + bot_runs.CLOSING_WAIT,
                   lambda run_id=run.pk: tell_missed_closing(run_id))


def tell_missed_closing(run_id: int) -> None:
    run = BotRun.objects.select_related("player").filter(pk=run_id).first()
    if run is not None and bot_runs.closing_missed(run, now()):
        bot_runs.told_status(run, run.status)


def arm_round_end(found: Round) -> None:
    if found.ends_at is None:
        timers.cancel(round_end(found.pk))
        return
    arm_at(round_end(found.pk), found.ends_at, lambda: end_at_limit(found.pk))


def end_at_limit(round_id: int) -> None:
    found = stored_round(round_id)
    if found is None or found.phase != lifecycle.RUNNING or found.ends_at is None:
        return
    if found.ends_at > now():
        arm_round_end(found)
        return
    still_running(lifecycle.end_if_due(found, at=found.ends_at))


def arm_benign_pass(found: Round, when: datetime | None = None) -> None:
    if not customers.benign_cases(found):
        return
    arm_at(benign_pass(found.pk), when or customers.next_pass_at(found), lambda: pass_benign(found.pk))


def pass_benign(round_id: int) -> None:
    found = stored_round(round_id)
    if found is None or found.phase != lifecycle.RUNNING or lifecycle.is_ending(found):
        return
    passed_at = now()
    customers.catch_up(found, passed_at)
    found = lifecycle.end_if_due(found)
    if found.phase == lifecycle.RUNNING and not lifecycle.is_ending(found):
        arm_benign_pass(found, max(customers.next_pass_at(found), passed_at + customers.pass_interval()))


def arm_judge(found: Round, when: datetime | None = None) -> None:
    if found.ended is None or found.judged_at is not None:
        return
    arm_at(judge(found.pk), when or found.ended + lifecycle.judge_after(), lambda: judge_when_due(found.pk))


def judge_when_due(round_id: int) -> None:
    found = stored_round(round_id)
    if found is None or found.ended is None or found.judged_at is not None or found.ending_since is not None:
        return
    if found.ended + lifecycle.judge_after() > now():
        arm_judge(found)
        return
    caught_up = lifecycle.logs_caught_up(found)
    if not caught_up and not lifecycle.logs_wait_over(found, now()):
        arm_judge(found, now() + lifecycle.LOGS_POLL)
        return
    if lifecycle.judge_late(found, now(), logs_caught_up=caught_up):
        records.keep_when_due(found)
        records.work_out_ahead(found)
        return
    held = stored_round(round_id)
    if (held is not None and held.judged_at is None and held.ending_since is None
            and held.reading_since is not None):
        arm_judge(held, held.reading_since + lifecycle.READ_ABANDONED)


def arm_start_abandoned(found: Round, pressed: datetime) -> None:
    arm_at(start_abandoned(found.pk), pressed + lifecycle.START_ABANDONED,
           lambda: lifecycle.give_back_abandoned_starts(now()))


def arm_expiry(held: Allocation) -> None:
    if held.closed is not None:
        timers.cancel(expiry(held.pk))
        return
    arm_at(expiry(held.pk), held.expires_at, lambda: expire_when_due(held.pk))


def expire_when_due(allocation_id: int) -> None:
    held = Allocation.objects.filter(pk=allocation_id).first()
    if held is None or held.closed is not None or held.pk in allocations.kept_open:
        return
    if held.expires_at > now():
        arm_expiry(held)
        return
    allocations.close_allocation(held, "allocation_expired")


def kept_open_left(allocation_id: int) -> None:
    held = Allocation.objects.filter(pk=allocation_id).first()
    if held is not None:
        arm_expiry(held)


def allocation_opened(held: Allocation) -> None:
    arm_expiry(held)
    arm_check(held)
    allocation_changed(held.pk)


def allocation_closed(held: Allocation, hold: slot_builds.SlotBuild | None) -> None:
    allocation_changed(held.pk)
    timers.cancel(expiry(held.pk))
    if held.closed is not None:
        arm_retention(held.closed + retained_for())
    if hold is not None:
        timers.arm(close_hold(hold.slot), hold.deadline, take_over_closes)


def retained_for() -> timedelta:
    return timedelta(minutes=settings.RETAIN_CLOSED_MINUTES)


def arm_retention(due: datetime) -> None:
    armed = timers.armed_at(RETENTION)
    if armed is None or due.timestamp() < armed:
        arm_at(RETENTION, due, prune_due)


def prune_due() -> None:
    retention.prune(now())
    left = Allocation.objects.exclude(closed=None).order_by("closed").values_list("closed", flat=True).first()
    if left is not None:
        arm_retention(max(left + retained_for(), now() + timedelta(minutes=1)))


def take_over_closes() -> None:
    allocations.take_over_closes()
    follow_slot_builds()


def arm_check(held: Allocation) -> None:
    if held.purpose != allocations.CHECK:
        return
    base = held.closed or held.expires_at
    arm_at(check_settled(held.pk), base + checks.CLOSE_GRACE, lambda: settle_check(held.pk))


def settle_check(allocation_id: int) -> None:
    checks.settle(now())
    held = Allocation.objects.filter(pk=allocation_id).first()
    if held is not None and held.pk not in allocations.kept_open and checks.still_running(held.pk):
        arm_check(held)


def follow_slot_builds() -> None:
    kept = sandbox.store()
    for number in kept.slots():
        follow_slot(number)


def follow_slot(number: int) -> None:
    try:
        followed(slot_builds.standing(sandbox.store(), number))
    finally:
        slot_changed(number)


def slot_said_ready(number: int, role: str) -> None:
    with said_held:
        said_ready.setdefault(number, set()).add(role)


def all_said_ready(number: int) -> bool:
    with said_held:
        return READY_ROLES <= said_ready.get(number, set())


def said_by(number: int) -> str:
    with said_held:
        return ", ".join(sorted(said_ready.get(number, set()))) or "none"


def build_shown(held: slot_builds.SlotBuild) -> str:
    return f"{held.state}{', stood' if held.stood else ''}, ready said by {said_by(held.slot)}"


def arm_step(held: slot_builds.SlotBuild, due: float, at: float) -> None:
    timers.arm(slot_build_timer(held.slot), due, lambda: advance_slot_build(held.slot))
    logger.info("slot %s: next step in %.1f s, %s", held.slot, due - at, build_shown(held))


def slot_generation(number: int) -> int:
    return range_changes.seen(slot_changes_key(number))


def slot_changed(number: int) -> None:
    range_changes.tell(slot_changes_key(number), RANGE_CHANGED)


def wait_for_slot(number: int, seen: int, seconds: float) -> bool:
    return range_changes.wait(slot_changes_key(number), seen, seconds)


def allocation_changed(allocation_id: int) -> None:
    range_changes.tell(allocation_changes_key(allocation_id), RANGE_CHANGED)


def allocation_seen(held: Allocation) -> tuple[int, ...]:
    return range_changes.seen_all(allocation_keys(held))


def wait_for_allocation(held: Allocation, since: tuple[int, ...], seconds: float) -> bool:
    return range_changes.wait_any(allocation_keys(held), since, seconds)


def allocation_settled(held: Allocation) -> bool:
    return held.closed is not None and not checks.still_running(held.pk)


def range_seen() -> int:
    return range_changes.seen(RANGE_CHANGED)


def wait_for_range(since: int, seconds: float) -> bool:
    return range_changes.wait(RANGE_CHANGED, since, seconds)


def build_due(held: slot_builds.SlotBuild, at: float) -> float:
    if (held.state == slot_builds.CONFIGURING or not held.stood or all_said_ready(held.slot)
            or held.slot in notices_missed):
        soon = BUILD_FOLLOW_SECONDS if not held.stood else (
            TARGET_POLL_SECONDS if held.state == slot_builds.BUILDING and all_said_ready(held.slot)
            else READY_RETRY_SECONDS)
        return max(at, min(at + soon, held.deadline))
    return held.deadline


def followed(held: slot_builds.SlotBuild) -> None:
    key, at = slot_build_timer(held.slot), timers.now()
    if held.state != slot_builds.DELETING:
        deleting_since.pop(held.slot, None)
    if not held.running:
        with said_held:
            said_ready.pop(held.slot, None)
            notices_missed.discard(held.slot)
    if held.state == slot_builds.STARTING:
        arm_step(held, held.deadline, at)
    elif held.running:
        arm_step(held, build_due(held, at), at)
    elif held.state == slot_builds.DELETING:
        since = deleting_since.setdefault(held.slot, at)
        if at - since < GONE_WAIT_SECONDS:
            soon = min(at + GONE_POLL_SECONDS, held.deadline) if held.deadline > at else at + GONE_POLL_SECONDS
        else:
            soon = max(held.deadline, at + slot_builds.DELETE_RETRY_FIRST)
        arm_step(held, soon, at)
    else:
        timers.cancel(key)
        if held.state == slot_builds.REFILLING:
            timers.arm(close_hold(held.slot), held.deadline, take_over_closes)


def advance_slot_build(number: int) -> None:
    slot_steps.run_here(slot_build_timer(number), lambda: stepped_and_told(number))


def stepped_and_told(number: int) -> None:
    timers.cancel(slot_build_timer(number))
    try:
        stepped(number)
    finally:
        slot_changed(number)


def stepped(number: int) -> None:
    wait, began = TARGET_WAIT_SECONDS if all_said_ready(number) else 0.0, timers.now()
    logger.info("slot %s: a step starts, %s, holding up to %.0f s on the target", number,
                build_shown(slot_builds.standing(sandbox.store(), number)), wait)
    try:
        done = sandbox.advance_slot(number, wait)
    except Exception:
        logger.exception("advancing the build of slot %s failed after %.2f s", number, timers.now() - began)
        done = slot_builds.standing(sandbox.store(), number)
        if done.running or done.state == slot_builds.DELETING:
            arm_step(done, timers.now() + BUILD_FOLLOW_SECONDS, timers.now())
        return
    logger.info("slot %s: the step ended after %.2f s, %s", number, timers.now() - began, build_shown(done))
    if done.state == slot_builds.FAILED:
        allocations.close_failed_builds()
    followed(done)
    if done.state == slot_builds.IDLE:
        fill_soon()


def fill_soon() -> None:
    pool_fills.run(POOL_FILL, filled)


def filled() -> None:
    try:
        allocations.fill_pool()
    except errors.Conflict:
        return
    except RangeUnavailable as unreached:
        logger.warning("the pool fill did not reach the cloud: %s", unreached)


def arm_pool_check() -> None:
    timers.arm(POOL_CHECK, timers.now() + POOL_CHECK_SECONDS, pool_checked)


def pool_checked() -> None:
    try:
        filled()
    finally:
        arm_pool_check()


def advance_owed() -> None:
    for owed in slot_builds.owed(sandbox.store(), timers.now):
        advance_slot_build(owed.slot)


def guarded(what: str, work) -> None:
    try:
        work()
    except Exception:
        logger.exception("the startup sweep: %s failed", what)


def arm_from_store() -> None:
    guarded("giving back the abandoned starts", lifecycle.give_back_abandoned_starts)
    for found in Round.objects.select_related("allocation").filter(phase=lifecycle.STARTING):
        since = lifecycle.starting_since(found)
        if since is not None:
            arm_start_abandoned(found, since)
    for found in Round.objects.select_related("allocation").filter(phase=lifecycle.RUNNING):
        guarded(f"arming round {found.pk}", lambda found=found: arm_running(found))
    for found in Round.objects.select_related("allocation").filter(lifecycle.reads_owed()):
        guarded(f"reading round {found.pk} after its end",
                lambda found=found: lifecycle.apart(found, "reading the round after its end",
                                                    lambda one: lifecycle.end_reads(one, wait=True)))
    for found in Round.objects.select_related("allocation").filter(phase=lifecycle.ENDED, judged_at=None,
                                                                    ending_since=None):
        arm_judge(found)
    for held in Allocation.objects.filter(closed=None):
        allocation_opened(held)
    for held in Allocation.objects.exclude(closed=None):
        allocation_closed(held, None)
        arm_check(held)
    guarded("arming the bot closings", lambda: arm_bot_closings(
        BotRun.objects.filter(status=bot_runs.FINISHED, finished__gt=now() - bot_runs.CLOSING_WAIT)))
    guarded("settling the checks", lambda: checks.settle(now()))
    guarded("marking the builds whose ready notices a restart may have lost", mark_notices_missed)
    guarded("following the slot builds", follow_slot_builds)
    guarded("advancing the owed slot builds", advance_owed)
    guarded("handing out the site certificate", sandbox.hand_out_certificate)
    guarded("filling the pool", fill_soon)
    arm_pool_check()


def mark_notices_missed() -> None:
    kept = sandbox.store()
    running = {number for number in kept.slots() if slot_builds.standing(kept, number).running}
    with said_held:
        notices_missed.update(running)


def arm_running(found: Round) -> None:
    if found.ending_since is not None and not still_running(lifecycle.take_over_end(found)):
        return
    arm_round_end(found)
    arm_benign_pass(found)
    lifecycle.apart(found, "reading the round at startup", lifecycle.read_at_startup)


def still_running(taken: Round) -> bool:
    if taken.phase != lifecycle.RUNNING:
        return False
    if lifecycle.is_ending(taken):
        arm_at(round_end(taken.pk), taken.ending_since + lifecycle.END_ABANDONED, lambda: end_left(taken.pk))
        return False
    return True


def end_left(round_id: int) -> None:
    found = stored_round(round_id)
    if found is not None and still_running(lifecycle.take_over_end(found)):
        arm_round_end(found)
        arm_benign_pass(found)


def start() -> None:
    timers.start()
    threading.Thread(target=swept, name="cr-startup-sweep", daemon=True).start()


def swept() -> None:
    try:
        arm_from_store()
    except Exception:
        logger.exception("the startup sweep failed")
    finally:
        connection.close()
