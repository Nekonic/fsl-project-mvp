from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from cr import errors
from cr.config import configured
from sandbox import edge, pool, slot_builds, substrate
from sandbox.runner import NotBaked

SERVER_STATES = pool.SERVER_STATES
RETRY_AFTER = 30
NOT_FREE_RETRY_AFTER = 5
ROOM_REREADS = 2
BAKE_SCRIPT = "deploy/site/bake.sh"
SITE_IMAGE = "site"
DAY_ZONE = ZoneInfo("Asia/Seoul")
Hold = slot_builds.SlotBuild
Counts = Callable[[], Mapping[str, int]]
counted: list[Counts] = [dict]
baking = threading.Lock()

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Holder:
    allocation: int
    opened_by: str | None
    expires_at: datetime


@dataclass(frozen=True)
class SlotLine:
    slot: int
    wargame: str
    holder: Holder | None
    refill: dict


@dataclass(frozen=True)
class Opening:
    slot: int
    build: bool
    replacing: bool = False


@dataclass(frozen=True)
class Seen:
    numbers: tuple[int, ...]
    stacks: dict[int, tuple[str, str]]
    shares: dict[str, int]
    room: bool | None = None
    most: int = 0
    stale: frozenset[int] = frozenset()


class RoomUnread(Exception):
    pass


@dataclass(frozen=True)
class Places:
    slots: int
    in_use: int
    most_kept_ready: int
    kept_ready: int
    vcpus: int
    ram_mb: int


@dataclass(frozen=True)
class Removed:
    kind: str
    id: str


@dataclass(frozen=True)
class Fabric:
    present: tuple[str, ...]
    clean: bool
    created: tuple[str, ...] = ()


@dataclass(frozen=True)
class Server:
    host: str
    server: str
    status: str
    state: str = "unknown"


@dataclass(frozen=True)
class SlotStanding:
    slot: int
    wargame: str
    servers: tuple[Server, ...]
    blocked: tuple[str, ...]
    failures: tuple[str, ...]


def store() -> slot_builds.Store:
    return slot_builds.FileStore(configured().slot_builds.directory)


def clock() -> float:
    return time.time()


def numbers(whole, stacks: dict[int, tuple[str, str]] | None = None) -> list[int]:
    if not hasattr(whole, "in_slot"):
        return [1]
    standing = standing_stacks(whole) if stacks is None else stacks
    return sorted(set(range(1, whole.slots + 1)) | set(standing))


def count_by(provider: Counts) -> Counts:
    before = counted[0]
    counted[0] = provider
    return before


def shares() -> dict[str, int]:
    if pool_held_empty():
        return {}
    return {wargame: int(count) for wargame, count in counted[0]().items() if count}


def emptied_mark() -> Path:
    return Path(configured().slot_builds.directory) / "pool-emptied"


def pool_held_empty() -> bool:
    return emptied_mark().exists()


def hold_pool_empty() -> None:
    mark = emptied_mark()
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.touch()


def let_pool_fill() -> None:
    emptied_mark().unlink(missing_ok=True)


def built_on(created: str) -> datetime | None:
    try:
        made = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        return None
    return made if made.tzinfo else made.replace(tzinfo=UTC)


def outdated(plan) -> bool:
    made = built_on(plan.created) if plan.created else None
    if made is None:
        return False
    return made.astimezone(DAY_ZONE).date() < datetime.fromtimestamp(clock(), DAY_ZONE).date()


def unusable(plan) -> bool:
    return bool(plan.stale) or plan.broken or outdated(plan)


def standing_stacks(whole) -> dict[int, tuple[str, str]]:
    return whole.standing_stacks() if hasattr(whole, "standing_stacks") else {}


def slot_ready(number: int | None) -> bool:
    return number is not None and slot_builds.standing(store(), number).state == slot_builds.IDLE


def build_failure(number: int | None) -> str | None:
    if number is None:
        return None
    held = slot_builds.standing(store(), number)
    return (held.reason or "the build failed") if held.state == slot_builds.FAILED else None


def connect_ahead(allocation) -> list[str]:
    one = substrate.allocation_range(allocation) if allocation.slot else None
    return one.connect_ahead() if one is not None and hasattr(one, "connect_ahead") else []


def has_room(whole) -> bool:
    return whole.has_room() if hasattr(whole, "has_room") else True


def stale_stacks(whole, wargame: str, stacks: dict[int, tuple[str, str]], held: set[int]) -> frozenset[int]:
    kept = store()
    ready = [number for number, stack in sorted(stacks.items()) if number not in held
             and stack == (wargame, pool.READY) and slot_builds.standing(kept, number).state == slot_builds.IDLE]
    if not ready or not hasattr(whole, "plan_slots"):
        return frozenset()
    return frozenset(number for number, plan in zip(ready, whole.plan_slots(ready)) if unusable(plan))


def seen(whole, wargame: str, held: set[int]) -> Seen:
    stacks = standing_stacks(whole)
    looked = Seen(numbers=tuple(numbers(whole, stacks)), stacks=stacks, shares=shares(), most=most_ranges(whole),
                  stale=stale_stacks(whole, wargame, stacks, held))
    try:
        likely = opening(replace(looked, room=True), wargame, held)
    except errors.Unavailable:
        return looked
    return replace(looked, room=has_room(whole)) if likely.build and not likely.replacing else looked


def most_ranges(whole) -> int:
    return whole.slots if hasattr(whole, "in_slot") else 0


def taken(stacks: dict[int, tuple[str, str]], kept, listed) -> int:
    owed = {number for number in listed if slot_builds.standing(kept, number).state in slot_builds.OWED}
    return len(set(stacks) | owed)


def at_most(most: int, stacks: dict[int, tuple[str, str]], kept, listed) -> bool:
    return bool(most) and taken(stacks, kept, listed) >= most


def range_size(whole) -> tuple[int, int]:
    return whole.range_size() if hasattr(whole, "range_size") else (0, 0)


def places(kept_ready: int) -> Places:
    whole, kept = substrate.whole_range(), store()
    stacks = standing_stacks(whole)
    most = most_ranges(whole)
    vcpus, ram_mb = range_size(whole) if kept_ready else (0, 0)
    return Places(slots=most, in_use=taken(stacks, kept, numbers(whole, stacks)), most_kept_ready=max(0, most - 1),
                  kept_ready=kept_ready, vcpus=vcpus * kept_ready, ram_mb=ram_mb * kept_ready)


def opening(looked: Seen, wargame: str, held: set[int], take_others: bool = False) -> Opening:
    if looked.room is None:
        hoped = opening(replace(looked, room=True), wargame, held, take_others)
        if hoped.build and not hoped.replacing:
            raise RoomUnread()
        return hoped
    kept = store()
    free = [number for number in looked.numbers if number not in held]
    states = {number: slot_builds.standing(kept, number) for number in free}
    stacks = looked.stacks
    full = at_most(looked.most, stacks, kept, looked.numbers)
    idle = [number for number in free if states[number].state == slot_builds.IDLE]
    ready = [number for number in idle if stacks.get(number) == (wargame, pool.READY) and number not in looked.stale]
    if ready:
        return Opening(ready[0], build=False)
    coming = [number for number in free if states[number].running and states[number].wargame == wargame]
    if coming:
        return Opening(coming[0], build=False)
    empty = [number for number in idle if number not in stacks]
    if empty and looked.room and not full:
        return Opening(empty[0], build=True)
    spare = [number for number in free if (states[number].state == slot_builds.FAILED and (
        number in stacks or (looked.room and not full))) or (
        states[number].state == slot_builds.IDLE and number in stacks and (number in looked.stale or (
            stacks[number][0] != wargame and not looked.shares.get(stacks[number][0]))))]
    if spare:
        return Opening(spare[0], build=True, replacing=spare[0] in stacks)
    others = [number for number in idle if take_others and number in stacks and stacks[number][0] != wargame]
    if others:
        return Opening(others[0], build=True, replacing=True)
    if take_others and any(states[number].busy for number in free):
        raise not_free_yet()
    raise quota_full()


def begin_build(number: int, wargame: str) -> slot_builds.Started:
    begun = slot_builds.start(store(), clock, number, wargame)
    if begun is None:
        raise unavailable()
    return begun


def unbegin_build(begun: slot_builds.Started | None) -> None:
    if begun is not None:
        slot_builds.unstart(store(), begun)


def build(chosen: Opening, wargame: str) -> None:
    kept, number = store(), chosen.slot
    started = slot_builds.standing(kept, number)
    try:
        slot = substrate.slot_range(number, wargame=wargame)
        replaced = tuple(ident for _, ident in slot.reset_slot()) if chosen.replacing else ()
        slot.ensure_slot(wargame=wargame)
    except Exception as failed:
        slot_builds.swap(kept, started, slot_builds.failed(started, str(failed) or type(failed).__name__))
        if isinstance(failed, errors.DomainError):
            raise
        raise unavailable() from failed
    slot_builds.started(kept, clock, number, replaced=replaced)


def unavailable() -> errors.Unavailable:
    return errors.Unavailable(code="range_unavailable", params={"retry_after": RETRY_AFTER})


def not_free_yet() -> errors.Unavailable:
    return errors.Unavailable(code="range_not_free_yet", params={"retry_after": NOT_FREE_RETRY_AFTER})


def quota_full() -> errors.Unavailable:
    return errors.Unavailable(code="range_quota_full")


def build_wait() -> float:
    return slot_builds.WAIT


class Choosing:
    def __init__(self):
        self.within = threading.Lock()

    def __enter__(self) -> Choosing:
        self.within.acquire()
        return self

    def __exit__(self, *raised) -> None:
        self.within.release()


def hold_for_close(slot: int | None) -> Hold | None:
    return slot_builds.hold_for_close(store(), slot, clock) if slot else None


def keep_close_hold(hold: Hold | None) -> Hold | None:
    if hold is None or hold.deadline - clock() > slot_builds.CLOSING_HOLD / 2:
        return hold
    kept = slot_builds.renewed(clock, hold)
    return kept if slot_builds.swap(store(), hold, kept) else hold


def let_go_of_close_hold(hold: Hold | None) -> None:
    if hold is not None:
        slot_builds.let_go_of_close_hold(store(), hold)


def write_now(number: int, write: Callable[[], bool]) -> bool:
    return write()


def short_of_share(whole, kept, wargame: str, slot: int, held: set[int]) -> bool:
    wanted = shares().get(wargame, 0)
    if not wanted:
        return False
    stacks = standing_stacks(whole)
    unfit = stale_stacks(whole, wargame, stacks, set(held) | {slot})
    have = 0
    for number in numbers(whole, stacks):
        if number == slot or number in held:
            continue
        state = slot_builds.standing(kept, number)
        if (state.running and state.wargame == wargame) or (
                state.state == slot_builds.IDLE and stacks.get(number) == (wargame, pool.READY)
                and number not in unfit):
            have += 1
    return have < wanted


def return_slot(hold: Hold | None, wargame: str, held: set[int] = frozenset(),
                unheld: Callable[[int, Callable[[], bool]], bool] = write_now, rebuild: bool = True) -> bool:
    if hold is None:
        return False
    kept, number = store(), hold.slot
    returning = slot_builds.renewed(clock, hold)
    if not unheld(number, lambda: slot_builds.swap(kept, hold, returning)):
        return False
    whole = substrate.whole_range()
    try:
        replaced = tuple(ident for _, ident in substrate.slot_range(number).reset_slot())
        rebuilding = rebuild and short_of_share(whole, kept, wargame, number, set(held))
    except Exception as failed:
        slot_builds.swap(kept, returning, slot_builds.removing(clock, number, str(failed) or type(failed).__name__))
        if not isinstance(failed, errors.DomainError):
            raise
        return True
    slot_builds.swap(kept, returning, slot_builds.building(clock, number, wargame, replaced=replaced)
                if rebuilding else slot_builds.removing(clock, number))
    return True


def slot_wargame(stacks: dict[int, tuple[str, str]], kept, number: int) -> str:
    return stacks[number][0] if number in stacks else slot_builds.standing(kept, number).wargame


def slots(holders: dict[int, Holder]) -> list[SlotLine]:
    whole, kept = substrate.whole_range(), store()
    stacks = standing_stacks(whole)
    return [SlotLine(slot=number, wargame=slot_wargame(stacks, kept, number), holder=holders.get(number),
                     refill=slot_builds.standing(kept, number).shown()) for number in numbers(whole, stacks)]


def cloud_range():
    return substrate.whole_range()


def images() -> list:
    return list(cloud_range().images())


def bake_site(wargame: str, version: int, docker: str) -> str:
    script = (Path(configured().range.source) / BAKE_SCRIPT).read_text(encoding="utf-8")
    with baking:
        return cloud_range().bake(f"{SITE_IMAGE}-{wargame}-v{version}-{uuid.uuid4().hex[:6]}",
                                  script.replace("@site@", docker))


def drop_site_images(wargame: str, kept: Container[str]) -> list[str]:
    return cloud_range().drop_images(re.compile(rf"{SITE_IMAGE}-{re.escape(wargame)}-v\d+-[0-9a-f]{{6}}"), kept)


def removed(pairs) -> list[Removed]:
    return [Removed(kind=kind, id=str(ident)) for kind, ident in pairs]


def fabric_state() -> Fabric:
    plan = cloud_range().plan_fabric()
    return Fabric(present=tuple(plan.present), clean=plan.clean)


def build_fabric() -> Fabric:
    plan = cloud_range().ensure_fabric()
    return Fabric(present=tuple(plan.present), clean=plan.clean, created=plan.made)


def remove_fabric() -> list[Removed]:
    return removed(cloud_range().teardown_fabric())


def remove_leftovers() -> list[Removed]:
    return removed(cloud_range().clean_leftovers())


class SharedRead:
    def __init__(self):
        self.lock = threading.Lock()
        self.running: dict | None = None

    def __call__(self, read: Callable[[], Any]) -> Any:
        with self.lock:
            joined = self.running
            if joined is None:
                joined = self.running = {"done": threading.Event()}
                leading = True
            else:
                leading = False
        if not leading:
            joined["done"].wait()
            if "failed" in joined:
                raise joined["failed"]
            return joined["answer"]
        try:
            joined["answer"] = read()
        except BaseException as failed:
            joined["failed"] = failed
            raise
        finally:
            with self.lock:
                self.running = None
            joined["done"].set()
        return joined["answer"]


pool_read = SharedRead()


def pool_standing() -> list[SlotStanding]:
    return pool_read(read_pool_standing)


def read_pool_standing() -> list[SlotStanding]:
    whole = cloud_range()
    listed = numbers(whole)
    return [SlotStanding(slot=number, wargame=plan.wargame,
                         servers=tuple(Server(host=host, server=server, status=status, state=pool.server_state(status))
                                       for host, server, status in plan.standing),
                         blocked=tuple(plan.blocked), failures=tuple(plan.failures))
            for number, plan in zip(listed, whole.plan_slots(listed))]


def take_over_closes(held: set[int], unheld: Callable[[int, Callable[[], bool]], bool] = write_now) -> list[int]:
    kept = store()
    taken = []
    for number in kept.slots():
        left = slot_builds.standing(kept, number)
        if number in held or left.state != slot_builds.REFILLING or slot_builds.held_while_closing(kept, number, clock):
            continue
        try:
            if not return_slot(left, left.wargame, held, unheld):
                continue
        except Exception:
            logger.exception("returning slot %s, which its closer left held, failed", number)
        taken.append(number)
    return taken


def fill_pool(held: set[int], unheld: Callable[[int, Callable[[], bool]], bool] = write_now) -> None:
    whole, kept = cloud_range(), store()
    take_over_closes(held, unheld)
    wanted = shares()
    stacks = standing_stacks(whole)
    free = [number for number in numbers(whole, stacks) if number not in held]
    states = {number: slot_builds.standing(kept, number) for number in free}

    def swapped(number: int, fresh: slot_builds.SlotBuild) -> bool:
        if not unheld(number, lambda: slot_builds.swap(kept, states[number], fresh)):
            return False
        states[number] = fresh
        return True

    def built(number: int, wargame: str) -> bool:
        return swapped(number, slot_builds.building(clock, number, wargame))

    def removed(number: int) -> bool:
        return swapped(number, slot_builds.removing(clock, number))

    def rebuilt(number: int, wargame: str) -> bool:
        if number not in stacks:
            return built(number, wargame)
        if not removed(number):
            return False
        try:
            replaced = tuple(ident for _, ident in whole.in_slot(number).reset_slot())
        except Exception:
            logger.exception("deleting slot %s's stack before it is built again failed", number)
            return False
        return swapped(number, slot_builds.building(clock, number, wargame, replaced=replaced))

    standing = [number for number in free if states[number].state == slot_builds.IDLE and number in stacks]
    listed, most = numbers(whole, stacks), most_ranges(whole)
    have: Counter = Counter()
    worn = []
    for number, plan in zip(standing, whole.plan_slots(standing)):
        wargame = plan.wargame or stacks[number][0]
        if unusable(plan):
            worn.append((number, wargame))
        elif have[wargame] < wanted.get(wargame, 0):
            have[wargame] += 1
        else:
            removed(number)
    for number in free:
        if states[number].running and not wanted.get(states[number].wargame):
            removed(number)
    have.update(states[number].wargame for number in free if states[number].running)
    for number, wargame in worn:
        if have[wargame] >= wanted.get(wargame, 0):
            removed(number)
        elif rebuilt(number, wargame):
            have[wargame] += 1
    for number in free:
        failed = states[number]
        if failed.state != slot_builds.FAILED:
            continue
        if have[failed.wargame] >= wanted.get(failed.wargame, 0):
            removed(number)
        elif (number in stacks or not at_most(most, stacks, kept, listed)) and rebuilt(number, failed.wargame):
            have[failed.wargame] += 1
    empty = iter([number for number in free if states[number].state == slot_builds.IDLE and number not in stacks])
    for wargame, count in wanted.items():
        while have[wargame] < count:
            number = next(empty, None)
            if number is None or at_most(most, stacks, kept, listed):
                return
            if built(number, wargame):
                have[wargame] += 1


def empty_pool() -> list[Removed]:
    whole, kept = cloud_range(), store()
    listed = [number for number in numbers(whole) if not slot_builds.held_while_closing(kept, number, clock)]
    for number in listed:
        slot_builds.release(kept, number)
    return [one for number in listed for one in removed(whole.in_slot(number).teardown_slot())]


_handed_out: dict[int, str] = {}


def hand_out_certificate() -> list[int]:
    settings = configured()
    held = edge.held_certificate(settings.edge.certificates)
    if held is None:
        return []
    whole = substrate.whole_range()
    if not hasattr(whole, "in_slot"):
        return []
    standing = sorted(standing_stacks(whole))
    for gone in set(_handed_out) - set(standing):
        del _handed_out[gone]
    handed = []
    for number in standing:
        if _handed_out.get(number) == held.fingerprint or not slot_ready(number):
            continue
        try:
            if edge.certified(whole.in_slot(number).runner(settings.edge.role), held):
                handed.append(number)
        except Exception:
            logger.exception("slot %s's edge did not take the site certificate %s", number, held.fingerprint)
            continue
        _handed_out[number] = held.fingerprint
    return handed


def advance_slot(number: int, wait: float = 0.0) -> slot_builds.SlotBuild:
    kept = store()
    owed = slot_builds.standing(kept, number)
    whole = substrate.whole_range()
    reached = whole.in_slot(number, owed.wargame) if hasattr(whole, "in_slot") else whole
    return slot_builds.advance(kept, clock, reached, wait)

