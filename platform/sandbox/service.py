from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from cr import errors
from cr.config import configured
from sandbox import edge, pool, refill, substrate

SERVER_STATES = pool.SERVER_STATES
RETRY_AFTER = 30
ROOM_REREADS = 2
Hold = refill.Refill

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SlotLine:
    slot: int
    wargame: str
    allocation: int | None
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


def store() -> refill.Store:
    return refill.FileStore(configured().refill.directory)


def clock() -> float:
    return time.time()


def numbers(whole, stacks: dict[int, tuple[str, str]] | None = None) -> list[int]:
    if not hasattr(whole, "in_slot"):
        return [1]
    standing = standing_stacks(whole) if stacks is None else stacks
    return sorted(set(range(1, whole.slots + 1)) | set(standing))


def shares(whole) -> dict[str, int]:
    return dict(getattr(whole, "shares", None) or {})


def standing_stacks(whole) -> dict[int, tuple[str, str]]:
    return whole.standing_stacks() if hasattr(whole, "standing_stacks") else {}


def slot_ready(number: int | None) -> bool:
    return number is not None and refill.standing(store(), number).state == refill.IDLE


def build_failure(number: int | None) -> str | None:
    if number is None:
        return None
    held = refill.standing(store(), number)
    return (held.reason or "the build failed") if held.state == refill.FAILED else None


def connect_ahead(allocation) -> list[str]:
    one = substrate.allocation_range(allocation) if allocation.slot else None
    return one.connect_ahead() if one is not None and hasattr(one, "connect_ahead") else []


def has_room(whole) -> bool:
    return whole.has_room() if hasattr(whole, "has_room") else True


def stale_stacks(whole, wargame: str, stacks: dict[int, tuple[str, str]], held: set[int]) -> frozenset[int]:
    kept = store()
    ready = [number for number, stack in sorted(stacks.items()) if number not in held
             and stack == (wargame, pool.READY) and refill.standing(kept, number).state == refill.IDLE]
    if not ready or not hasattr(whole, "plan_slots"):
        return frozenset()
    return frozenset(number for number, plan in zip(ready, whole.plan_slots(ready)) if plan.stale)


def seen(whole, wargame: str, held: set[int]) -> Seen:
    stacks = standing_stacks(whole)
    looked = Seen(numbers=tuple(numbers(whole, stacks)), stacks=stacks, shares=shares(whole), most=most_ranges(whole),
                  stale=stale_stacks(whole, wargame, stacks, held))
    try:
        likely = opening(replace(looked, room=True), wargame, held)
    except errors.Unavailable:
        return looked
    return replace(looked, room=has_room(whole)) if likely.build and not likely.replacing else looked


def most_ranges(whole) -> int:
    return whole.slots if hasattr(whole, "in_slot") else 0


def at_most(most: int, stacks: dict[int, tuple[str, str]], kept, listed) -> bool:
    owed = {number for number in listed if refill.standing(kept, number).state in refill.OWED}
    return bool(most) and len(set(stacks) | owed) >= most


def opening(looked: Seen, wargame: str, held: set[int]) -> Opening:
    if looked.room is None:
        hoped = opening(replace(looked, room=True), wargame, held)
        if hoped.build and not hoped.replacing:
            raise RoomUnread()
        return hoped
    kept = store()
    free = [number for number in looked.numbers if number not in held]
    states = {number: refill.standing(kept, number) for number in free}
    stacks = looked.stacks
    full = at_most(looked.most, stacks, kept, looked.numbers)
    idle = [number for number in free if states[number].state == refill.IDLE]
    ready = [number for number in idle if stacks.get(number) == (wargame, pool.READY) and number not in looked.stale]
    if ready:
        return Opening(ready[0], build=False)
    coming = [number for number in free if states[number].running and states[number].wargame == wargame]
    if coming:
        return Opening(coming[0], build=False)
    empty = [number for number in idle if number not in stacks]
    if empty and looked.room and not full:
        return Opening(empty[0], build=True)
    spare = [number for number in free if (states[number].state == refill.FAILED and (
        number in stacks or (looked.room and not full))) or (
        states[number].state == refill.IDLE and number in stacks and (number in looked.stale or (
            stacks[number][0] != wargame and not looked.shares.get(stacks[number][0]))))]
    if spare:
        return Opening(spare[0], build=True, replacing=spare[0] in stacks)
    raise quota_full()


def begin_build(number: int, wargame: str) -> refill.Started:
    begun = refill.start(store(), clock, number, wargame)
    if begun is None:
        raise unavailable()
    return begun


def unbegin_build(begun: refill.Started | None) -> None:
    if begun is not None:
        refill.unstart(store(), begun)


def build(chosen: Opening, wargame: str) -> None:
    kept, number = store(), chosen.slot
    started = refill.standing(kept, number)
    try:
        slot = substrate.slot_range(number, wargame=wargame)
        replaced = tuple(ident for _, ident in slot.reset_slot()) if chosen.replacing else ()
        slot.ensure_slot(wargame=wargame)
    except Exception as failed:
        refill.swap(kept, started, replace(started, state=refill.FAILED, reason=str(failed) or type(failed).__name__))
        if isinstance(failed, errors.DomainError):
            raise
        raise unavailable() from failed
    refill.started(kept, clock, number, replaced=replaced)


def unavailable() -> errors.Unavailable:
    return errors.Unavailable(code="range_unavailable", params={"retry_after": RETRY_AFTER})


def quota_full() -> errors.Unavailable:
    return errors.Unavailable(code="range_quota_full")


def build_wait() -> float:
    return refill.WAIT


class Choosing:
    def __init__(self):
        self.within = threading.Lock()
        self.across = None

    def __enter__(self) -> Choosing:
        self.within.acquire()
        try:
            self.across = refill.across_processes(store(), "choosing")
            self.across.__enter__()
        except BaseException:
            self.within.release()
            raise
        return self

    def __exit__(self, *raised) -> None:
        try:
            self.across.__exit__(*raised)
        finally:
            self.within.release()


def hold_for_refill(slot: int | None) -> Hold | None:
    return refill.hold_for_refill(store(), slot, clock) if slot else None


def let_go_of_refill(hold: Hold | None) -> None:
    if hold is not None:
        refill.let_go_of_refill(store(), hold)


def short_of_share(whole, kept, wargame: str, slot: int, held: set[int]) -> bool:
    wanted = shares(whole).get(wargame, 0)
    if not wanted:
        return False
    stacks = standing_stacks(whole)
    stale = stale_stacks(whole, wargame, stacks, set(held) | {slot})
    have = 0
    for number in numbers(whole, stacks):
        if number == slot or number in held:
            continue
        state = refill.standing(kept, number)
        if (state.running and state.wargame == wargame) or (
                state.state == refill.IDLE and stacks.get(number) == (wargame, pool.READY) and number not in stale):
            have += 1
    return have < wanted


def write_now(number: int, write: Callable[[], bool]) -> bool:
    return write()


def return_slot(hold: Hold | None, wargame: str, held: set[int] = frozenset(),
                unheld: Callable[[int, Callable[[], bool]], bool] = write_now, rebuild: bool = True) -> bool:
    if hold is None:
        return False
    kept, number = store(), hold.slot
    returning = refill.renewed(clock, hold)
    if not unheld(number, lambda: refill.swap(kept, hold, returning)):
        return False
    whole = substrate.whole_range()
    try:
        replaced = tuple(ident for _, ident in substrate.slot_range(number).reset_slot())
        rebuilding = rebuild and short_of_share(whole, kept, wargame, number, set(held))
    except Exception as failed:
        refill.swap(kept, returning, refill.removing(clock, number, str(failed) or type(failed).__name__))
        if not isinstance(failed, errors.DomainError):
            raise
        return True
    refill.swap(kept, returning, refill.building(clock, number, wargame, replaced=replaced)
                if rebuilding else refill.removing(clock, number))
    return True


def slot_wargame(stacks: dict[int, tuple[str, str]], kept, number: int) -> str:
    return stacks[number][0] if number in stacks else refill.standing(kept, number).wargame


def slots(holders: dict[int, int]) -> list[SlotLine]:
    whole, kept = substrate.whole_range(), store()
    stacks = standing_stacks(whole)
    return [SlotLine(slot=number, wargame=slot_wargame(stacks, kept, number), allocation=holders.get(number),
                     refill=refill.standing(kept, number).shown()) for number in numbers(whole, stacks)]


def cloud_range():
    whole = substrate.whole_range()
    if not hasattr(whole, "ensure_fabric"):
        raise errors.Conflict(code="range_not_cloud")
    return whole


def images() -> list:
    return list(cloud_range().images())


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
        left = refill.standing(kept, number)
        if number in held or left.state != refill.REFILLING or refill.held_while_closing(kept, number, clock):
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
    wanted = shares(whole)
    stacks = standing_stacks(whole)
    free = [number for number in numbers(whole, stacks) if number not in held]
    states = {number: refill.standing(kept, number) for number in free}

    def swapped(number: int, fresh: refill.Refill) -> bool:
        return unheld(number, lambda: refill.swap(kept, states[number], fresh))

    def built(number: int, wargame: str) -> bool:
        return swapped(number, refill.building(clock, number, wargame))

    def removed(number: int) -> bool:
        return swapped(number, refill.removing(clock, number))

    standing = [number for number in free if states[number].state == refill.IDLE and number in stacks]
    listed, most = numbers(whole, stacks), most_ranges(whole)
    have: Counter = Counter()
    broken = []
    for number, plan in zip(standing, whole.plan_slots(standing)):
        wargame = plan.wargame or stacks[number][0]
        if not plan.active:
            broken.append((number, wargame))
        elif have[wargame] < wanted.get(wargame, 0):
            have[wargame] += 1
        else:
            removed(number)
    have.update(states[number].wargame for number in free if states[number].running)
    for number, wargame in broken:
        if have[wargame] >= wanted.get(wargame, 0):
            removed(number)
        elif built(number, wargame):
            have[wargame] += 1
    for number in free:
        failed = states[number]
        if failed.state != refill.FAILED:
            continue
        if have[failed.wargame] >= wanted.get(failed.wargame, 0):
            removed(number)
        elif (number in stacks or not at_most(most, stacks, kept, listed)) and built(number, failed.wargame):
            have[failed.wargame] += 1
    empty = iter([number for number in free if states[number].state == refill.IDLE and number not in stacks])
    for wargame, count in wanted.items():
        while have[wargame] < count:
            number = next(empty, None)
            if number is None or at_most(most, stacks, kept, listed):
                return
            if built(number, wargame):
                have[wargame] += 1


def empty_pool() -> list[Removed]:
    whole, kept = cloud_range(), store()
    listed = numbers(whole)
    for number in listed:
        refill.release(kept, number)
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


def advance_refills() -> list[refill.Refill]:
    kept, whole = store(), substrate.whole_range()
    done = []
    for owed in refill.owed(kept, clock):
        try:
            reached = whole.in_slot(owed.slot, owed.wargame) if hasattr(whole, "in_slot") else whole
            done.append(refill.advance(kept, clock, reached))
        except Exception:
            logger.exception("advancing the refill of slot %s failed", owed.slot)
    return done


def keep_refilling(every: float, rounds: int | None = None, pause: Callable[[float], None] = time.sleep,
                   also: Callable[[], None] | None = None) -> int:
    done = 0
    while rounds is None or done < rounds:
        started = time.monotonic()
        try:
            advance_refills()
        except Exception:
            logger.exception("advancing the slot refills failed")
        if also is not None:
            try:
                also()
            except Exception:
                logger.exception("reading the rounds nobody reads failed")
        done += 1
        if rounds is None or done < rounds:
            pause(max(0.0, every - (time.monotonic() - started)))
    return done
