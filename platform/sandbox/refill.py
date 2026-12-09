from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Protocol

from sandbox.runner import Drifted, RangeUnavailable

IDLE = "idle"
STARTING = "starting"
BUILDING = "building"
CONFIGURING = "configuring"
FAILED = "failed"
REFILLING = "refilling"
DELETING = "deleting"
RUNNING = (STARTING, BUILDING, CONFIGURING)
OWED = RUNNING + (DELETING,)
WAIT = 1800.0
CLOSING_HOLD = 600.0
START_HOLD = 120.0
DELETE_WAIT = 600.0

Clock = Callable[[], float]


@dataclass(frozen=True)
class Refill:
    slot: int
    state: str = IDLE
    wargame: str = ""
    replaced: tuple[str, ...] = ()
    deadline: float = 0.0
    reason: str = ""

    @property
    def running(self) -> bool:
        return self.state in RUNNING

    def shown(self) -> dict:
        busy = self.running or self.state in (REFILLING, DELETING)
        return {"state": "running" if busy else self.state, "reason": self.reason}


class Store(Protocol):
    def get(self, slot: int) -> Refill | None:
        ...

    def put(self, refill: Refill) -> None:
        ...

    def slots(self) -> list[int]:
        ...


class FileStore:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def _path(self, slot: int) -> Path:
        return self.directory / f"slot-{int(slot)}.json"

    def get(self, slot: int) -> Refill | None:
        try:
            held = json.loads(self._path(slot).read_text())
        except (OSError, ValueError):
            return None
        return Refill(**{**held, "replaced": tuple(held.get("replaced") or ())})

    def put(self, refill: Refill) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self._path(refill.slot)
        fresh = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}")
        fresh.write_text(json.dumps(asdict(refill)))
        fresh.replace(target)

    def slots(self) -> list[int]:
        if not self.directory.is_dir():
            return []
        return sorted(int(path.stem.removeprefix("slot-")) for path in self.directory.glob("slot-*.json"))

    @contextmanager
    def locked(self, name: str) -> Iterator[None]:
        self.directory.mkdir(parents=True, exist_ok=True)
        with open(self.directory / f".{name}.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield


_claiming = threading.Lock()


def across_processes(store: Store, name: str):
    return store.locked(name) if hasattr(store, "locked") else nullcontext()


@contextmanager
def _guarded(store: Store) -> Iterator[None]:
    with _claiming, across_processes(store, "refill"):
        yield


def standing(store: Store, slot: int) -> Refill:
    return store.get(slot) or Refill(slot=slot)


def owed(store: Store, clock: Clock = time.time) -> list[Refill]:
    return [refill for slot in store.slots() if (refill := standing(store, slot)).state in OWED
            and not (refill.state == STARTING and refill.deadline > clock())]


def claim(store: Store, clock: Clock, slot: int, wargame: str = "", replaced: tuple[str, ...] = (),
          wait: float = WAIT) -> bool:
    with _guarded(store):
        if standing(store, slot).state in OWED:
            return False
        store.put(Refill(slot=slot, state=BUILDING, wargame=wargame, replaced=tuple(replaced),
                         deadline=clock() + wait))
        return True


def start(store: Store, clock: Clock, slot: int, wargame: str, replaced: tuple[str, ...] = ()) -> bool:
    with _guarded(store):
        if standing(store, slot).state not in (IDLE, FAILED):
            return False
        store.put(Refill(slot=slot, state=STARTING, wargame=wargame, replaced=tuple(replaced),
                         deadline=clock() + START_HOLD))
        return True


def started(store: Store, clock: Clock, slot: int, wait: float = WAIT) -> None:
    with _guarded(store):
        held = standing(store, slot)
        if held.state == STARTING:
            store.put(replace(held, state=BUILDING, deadline=clock() + wait))


def rebuild(store: Store, clock: Clock, slot: int, wargame: str, replaced: tuple[str, ...] = (),
            wait: float = WAIT) -> None:
    with _guarded(store):
        store.put(Refill(slot=slot, state=BUILDING, wargame=wargame, replaced=tuple(replaced),
                         deadline=clock() + wait))


def deleting(store: Store, clock: Clock, slot: int, wait: float = DELETE_WAIT) -> None:
    with _guarded(store):
        store.put(Refill(slot=slot, state=DELETING, deadline=clock() + wait))


def hold_for_refill(store: Store, slot: int, clock: Clock = time.time) -> bool:
    with _guarded(store):
        held = standing(store, slot)
        if held.state not in (IDLE, FAILED) and not held.running:
            return False
        store.put(Refill(slot=slot, state=REFILLING, wargame=held.wargame, deadline=clock() + CLOSING_HOLD))
        return True


def held_while_closing(store: Store, slot: int, clock: Clock = time.time) -> bool:
    held = standing(store, slot)
    return held.state == REFILLING and held.deadline > clock()


def let_go_of_refill(store: Store, slot: int) -> None:
    with _guarded(store):
        held = standing(store, slot)
        if held.state == REFILLING:
            store.put(Refill(slot=slot, wargame=held.wargame))


def swap(store: Store, expected: Refill, fresh: Refill) -> bool:
    with _guarded(store):
        if standing(store, expected.slot) != expected:
            return False
        store.put(fresh)
        return True


def building(clock: Clock, slot: int, wargame: str, wait: float = WAIT) -> Refill:
    return Refill(slot=slot, state=BUILDING, wargame=wargame, deadline=clock() + wait)


def removing(clock: Clock, slot: int, wait: float = DELETE_WAIT) -> Refill:
    return Refill(slot=slot, state=DELETING, deadline=clock() + wait)


def release(store: Store, slot: int) -> None:
    with _guarded(store):
        store.put(Refill(slot=slot))


def failed(store: Store, slot: int, reason: str) -> None:
    with _guarded(store):
        store.put(replace(standing(store, slot), state=FAILED, reason=reason))


def advance(store: Store, clock: Clock, adapter) -> Refill:
    started = standing(store, adapter.slot)
    if started.state not in OWED:
        return started
    try:
        refill = _deleted(started, clock, adapter) if started.state == DELETING else _stepped(
            replace(started, state=BUILDING, deadline=clock() + WAIT) if started.state == STARTING else started,
            clock, adapter)
    except Exception as exc:
        refill = replace(started, state=FAILED, reason=str(exc) or type(exc).__name__)
    with _guarded(store):
        now = standing(store, adapter.slot)
        if now != started:
            return now
        store.put(refill)
    return refill


def _stepped(refill: Refill, clock: Clock, adapter) -> Refill:
    if refill.state == BUILDING:
        if not _built(refill, adapter):
            return _waiting(refill, clock, f"slot {refill.slot}'s stack was not created and set up in time")
        refill = replace(refill, state=CONFIGURING)
    try:
        adapter.configure_slot()
    except RangeUnavailable as exc:
        return _waiting(refill, clock, f"slot {refill.slot} was not set up in time: {exc}")
    return Refill(slot=refill.slot, wargame=refill.wargame)


def _deleted(refill: Refill, clock: Clock, adapter) -> Refill:
    adapter.teardown_slot()
    if not adapter.has_stack():
        return Refill(slot=refill.slot)
    return _waiting(refill, clock, f"slot {refill.slot}'s stack was not deleted in time")


def _built(refill: Refill, adapter) -> bool:
    try:
        plan = adapter.ensure_slot(wargame=refill.wargame)
    except RangeUnavailable:
        return False
    if plan.failures:
        raise Drifted("; ".join(plan.failures))
    return plan.active and plan.stack_id not in refill.replaced


def _waiting(refill: Refill, clock: Clock, gave_up: str) -> Refill:
    if clock() >= refill.deadline:
        return replace(refill, state=FAILED, reason=gave_up)
    return refill
