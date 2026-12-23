from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Hashable, Iterable
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import connection

from cr import clock
from cr.changes import Changes
from sandbox import slot_builds
from sandbox import service as sandbox
from training.models import Allocation, BotRun, Round
from training.round import bot_runs
from training.traffic import customers

BUILD_FOLLOW_SECONDS = 5.0
READY_RETRY_SECONDS = 5.0
TARGET_POLL_SECONDS = 1.0
TARGET_WAIT_SECONDS = 30.0
GONE_POLL_SECONDS = 3.0
GONE_WAIT_SECONDS = 300.0
READY_ROLES = frozenset({"kali", "waf", "infra"})
POOL_CHECK_SECONDS = 600.0
ROUND_END = "round-end"
END_LEFT = "end-left"
BENIGN_PASS = "benign-pass"
JUDGE = "judge"
ABANDONED_START = "start-abandoned"
EXPIRY = "expiry"
RETAINED = "retention"
CHECK_SETTLED = "check"
CLOSE_HOLD = "close-hold"
SLOT_BUILD = "slot-build"
SLOT_STEP = "slot-step"
BOT_CLOSING = "bot-closing"
POOL_CHECKED = "pool-check"
POOL_FILLED = "pool-fill"
NOTICE = "notice"
KINDS = (ROUND_END, END_LEFT, BENIGN_PASS, JUDGE, ABANDONED_START, EXPIRY, RETAINED, CHECK_SETTLED, CLOSE_HOLD,
         SLOT_BUILD, SLOT_STEP, BOT_CLOSING, POOL_CHECKED, POOL_FILLED, NOTICE)
POOL_CHECK = (POOL_CHECKED, 0)
POOL_FILL = (POOL_FILLED, 0)

logger = logging.getLogger(__name__)
timers = clock.Timers(after_each=lambda: connection.close())
deleting_since: dict[int, float] = {}
said_ready: dict[int, set[str]] = {}
said_held = threading.Lock()
notices_missed: set[int] = set()
range_changes = Changes()
RANGE_CHANGED = ("range",)
account_changes = Changes()
OPEN_SEAT = None
handlers: dict[str, Callable[..., None]] = {}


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
    return (ROUND_END, round_id)


def benign_pass(round_id: int) -> tuple:
    return (BENIGN_PASS, round_id)


def judge(round_id: int) -> tuple:
    return (JUDGE, round_id)


def start_abandoned(round_id: int) -> tuple:
    return (ABANDONED_START, round_id)


def expiry(allocation_id: int) -> tuple:
    return (EXPIRY, allocation_id)


RETENTION = (RETAINED,)


def check_settled(allocation_id: int) -> tuple:
    return (CHECK_SETTLED, allocation_id)


def close_hold(slot: int) -> tuple:
    return (CLOSE_HOLD, slot)


def slot_build_timer(slot: int) -> tuple:
    return (SLOT_BUILD, slot)


def bot_closing(run_id: int) -> tuple:
    return (BOT_CLOSING, run_id)


def slot_changes_key(slot: int | None) -> tuple:
    return ("slot", slot)


def allocation_changes_key(allocation_id: int) -> tuple:
    return ("allocation", allocation_id)


def allocation_keys(held: Allocation) -> tuple:
    return allocation_changes_key(held.pk), slot_changes_key(held.slot)


def now() -> datetime:
    return datetime.fromtimestamp(timers.now(), UTC)


def handles(kind: str, handler: Callable[..., None]) -> None:
    if kind not in KINDS:
        raise LookupError(f"no timer is armed with the kind {kind!r}")
    handlers[kind] = handler


def handler_of(kind: str) -> Callable[..., None]:
    found = handlers.get(kind)
    if found is None:
        raise LookupError(f"nothing handles the kind {kind!r}: the module that does is not imported")
    return found


def arm(key: tuple, at: float, kind: str | None = None) -> None:
    named = kind or key[0]
    handler_of(named)
    timers.arm(key, at, lambda: handler_of(named)(*key[1:]))


def arm_at(key: tuple, when: datetime, kind: str | None = None) -> None:
    arm(key, when.timestamp(), kind)


def judge_after() -> timedelta:
    return timedelta(seconds=settings.JUDGE_AFTER_SECONDS)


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
            arm_at(bot_closing(run.pk), run.finished + bot_runs.CLOSING_WAIT)


def tell_missed_closing(run_id: int) -> None:
    run = BotRun.objects.select_related("player").filter(pk=run_id).first()
    if run is not None and bot_runs.closing_missed(run, now()):
        bot_runs.told_status(run, run.status)


def arm_round_end(found: Round) -> None:
    if found.ends_at is None:
        timers.cancel(round_end(found.pk))
        return
    arm_at(round_end(found.pk), found.ends_at)


def arm_end_left(found: Round, at: datetime) -> None:
    arm_at(round_end(found.pk), at, END_LEFT)


def arm_benign_pass(found: Round, when: datetime | None = None) -> None:
    if not customers.benign_cases(found):
        return
    arm_at(benign_pass(found.pk), when or customers.next_pass_at(found))


def arm_judge(found: Round, when: datetime | None = None) -> None:
    if found.ended is None or found.judged_at is not None:
        return
    arm_at(judge(found.pk), when or found.ended + judge_after())


def arm_start_abandoned(found: Round, at: datetime) -> None:
    arm_at(start_abandoned(found.pk), at)


def arm_expiry(held: Allocation) -> None:
    if held.closed is not None:
        timers.cancel(expiry(held.pk))
        return
    arm_at(expiry(held.pk), held.expires_at)


def kept_open_left(allocation_id: int) -> None:
    held = Allocation.objects.filter(pk=allocation_id).first()
    if held is not None:
        arm_expiry(held)


def allocation_opened(held: Allocation, check_grace: timedelta | None = None) -> None:
    arm_expiry(held)
    if check_grace is not None:
        arm_check(held.pk, (held.closed or held.expires_at) + check_grace)
    allocation_changed(held.pk)


def allocation_closed(held: Allocation, hold: slot_builds.SlotBuild | None) -> None:
    allocation_changed(held.pk)
    timers.cancel(expiry(held.pk))
    if held.closed is not None:
        arm_retention(held.closed + retained_for())
    if hold is not None:
        arm(close_hold(hold.slot), hold.deadline)


def retained_for() -> timedelta:
    return timedelta(minutes=settings.RETAIN_CLOSED_MINUTES)


def arm_retention(due: datetime) -> None:
    armed = timers.armed_at(RETENTION)
    if armed is None or due.timestamp() < armed:
        arm_at(RETENTION, due)


def arm_check(allocation_id: int, at: datetime) -> None:
    arm_at(check_settled(allocation_id), at)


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
    arm(slot_build_timer(held.slot), due)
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


def range_seen() -> int:
    return range_changes.seen(RANGE_CHANGED)


def wait_for_range(since: int, seconds: float) -> bool:
    return range_changes.wait(RANGE_CHANGED, since, seconds)


def rounds_changed(accounts: Iterable[int | None]) -> None:
    account_changes.tell(*accounts)


def rounds_seen(user_id: int) -> tuple[int, ...]:
    return account_changes.seen_all((user_id, OPEN_SEAT))


def wait_for_rounds(user_id: int, since: tuple[int, ...], seconds: float) -> bool:
    return account_changes.wait_any((user_id, OPEN_SEAT), since, seconds)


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
            arm(close_hold(held.slot), held.deadline)


def advance_slot_build(number: int) -> None:
    step = handler_of(SLOT_STEP)
    slot_steps.run_here(slot_build_timer(number), lambda: step(number))


def fill_soon() -> None:
    pool_fills.run(POOL_FILL, handler_of(POOL_FILLED))


def arm_pool_check() -> None:
    arm(POOL_CHECK, timers.now() + POOL_CHECK_SECONDS)


def mark_notices_missed() -> None:
    kept = sandbox.store()
    running = {number for number in kept.slots() if slot_builds.standing(kept, number).running}
    with said_held:
        notices_missed.update(running)


handles(SLOT_BUILD, lambda number: advance_slot_build(number))
handles(BOT_CLOSING, lambda run_id: tell_missed_closing(run_id))
