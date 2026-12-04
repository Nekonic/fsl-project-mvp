from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cr import errors
from cr.config import configured
from sandbox import pool, refill, substrate

SERVER_STATES = pool.SERVER_STATES
RETRY_AFTER = 30

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SlotLine:
    slot: int
    wargame: str
    allocation: int | None
    refill: dict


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


def numbers(whole) -> list[int]:
    return list(range(1, whole.slots + 1)) if hasattr(whole, "in_slot") else [1]


def assigned(whole, number: int) -> str:
    return whole.in_slot(number).wargame if hasattr(whole, "in_slot") else ""


def slot_ready(number: int | None) -> bool:
    return number is not None and refill.standing(store(), number).state == refill.IDLE


def connect_ahead(allocation) -> list[str]:
    one = substrate.allocation_range(allocation) if allocation.slot else None
    return one.connect_ahead() if one is not None and hasattr(one, "connect_ahead") else []


def free_slot(whole, wargame: str, held: set[int]) -> int | None:
    return next((number for number in numbers(whole)
                 if number not in held and assigned(whole, number) in ("", wargame) and slot_ready(number)), None)


def unavailable() -> errors.Unavailable:
    return errors.Unavailable(code="range_unavailable", params={"retry_after": RETRY_AFTER})


def hold_for_refill(slot: int | None) -> bool:
    return bool(slot) and refill.hold_for_refill(store(), slot, clock)


def let_go_of_refill(slot: int | None) -> None:
    if slot:
        refill.let_go_of_refill(store(), slot)


def refill_slot(slot: int | None, wargame: str) -> None:
    if not slot:
        return
    kept = store()
    try:
        replaced = tuple(ident for _, ident in substrate.slot_range(slot).reset_slot())
    except Exception as failed:
        refill.failed(kept, slot, str(failed) or type(failed).__name__)
        if not isinstance(failed, errors.DomainError):
            raise
        return
    refill.claim(kept, clock, slot, wargame, replaced, wait=configured().refill.wait)


def slots(holders: dict[int, int]) -> list[SlotLine]:
    whole, kept = substrate.whole_range(), store()
    return [SlotLine(slot=number, wargame=assigned(whole, number), allocation=holders.get(number),
                     refill=refill.standing(kept, number).shown()) for number in numbers(whole)]


def cloud_range():
    whole = substrate.whole_range()
    if not hasattr(whole, "ensure_fabric"):
        raise errors.Conflict(code="range_not_cloud")
    return whole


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
    return [SlotStanding(slot=number, wargame=plan.wargame or assigned(whole, number),
                         servers=tuple(Server(host=host, server=server, status=status, state=pool.server_state(status))
                                       for host, server, status in plan.standing),
                         blocked=tuple(plan.blocked), failures=tuple(plan.failures))
            for number, plan in zip(numbers(whole), whole.plan_slots())]


def standing_ready(kept, number: int, plan, wargame: str) -> bool:
    return refill.standing(kept, number).state == refill.IDLE and plan.active and plan.serves(wargame)


def fill_pool(held: set[int]) -> None:
    whole, kept = cloud_range(), store()
    free = [number for number in numbers(whole) if number not in held]
    idle = [number for number in free if refill.standing(kept, number).state == refill.IDLE]
    ready = {number for number, plan in zip(idle, whole.plan_slots(idle))
             if standing_ready(kept, number, plan, assigned(whole, number))}
    for number in free:
        if number not in ready and not refill.held_while_closing(kept, number, clock):
            refill.claim(kept, clock, number, assigned(whole, number), wait=configured().refill.wait)


def empty_pool() -> list[Removed]:
    whole, kept = cloud_range(), store()
    for number in numbers(whole):
        refill.release(kept, number)
    return [one for number in numbers(whole) for one in removed(whole.in_slot(number).teardown_slot())]


def advance_refills() -> list[refill.Refill]:
    kept, whole = store(), substrate.whole_range()
    return [refill.advance(kept, clock, whole.in_slot(owed.slot) if hasattr(whole, "in_slot") else whole)
            for owed in refill.owed(kept)]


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
