from __future__ import annotations

import fcntl
import json
import os
import threading
import time
import uuid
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
DELETE_RETRY_FIRST = 30.0
DELETE_RETRY_MOST = 600.0

Clock = Callable[[], float]


@dataclass(frozen=True)
class Refill:
    slot: int
    state: str = IDLE
    wargame: str = ""
    replaced: tuple[str, ...] = ()
    deadline: float = 0.0
    reason: str = ""
    hold: str = ""
    tries: int = 0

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


@dataclass(frozen=True)
class Started:
    before: Refill
    written: Refill


def start(store: Store, clock: Clock, slot: int, wargame: str, replaced: tuple[str, ...] = ()) -> Started | None:
    with _guarded(store):
        before = standing(store, slot)
        if before.state not in (IDLE, FAILED):
            return None
        written = Refill(slot=slot, state=STARTING, wargame=wargame, replaced=tuple(replaced),
                         deadline=clock() + START_HOLD)
        store.put(written)
        return Started(before=before, written=written)


def unstart(store: Store, begun: Started) -> bool:
    return swap(store, begun.written, begun.before)


def started(store: Store, clock: Clock, slot: int, wait: float = WAIT, replaced: tuple[str, ...] = ()) -> None:
    with _guarded(store):
        held = standing(store, slot)
        if held.state == STARTING:
            store.put(replace(held, state=BUILDING, deadline=clock() + wait,
                              replaced=held.replaced + tuple(replaced)))


def hold_for_refill(store: Store, slot: int, clock: Clock = time.time) -> Refill | None:
    with _guarded(store):
        held = standing(store, slot)
        if held.state not in (IDLE, FAILED) and not held.running:
            return None
        hold = Refill(slot=slot, state=REFILLING, wargame=held.wargame, deadline=clock() + CLOSING_HOLD,
                      hold=uuid.uuid4().hex)
        store.put(hold)
        return hold


def renewed(clock: Clock, hold: Refill) -> Refill:
    return replace(hold, deadline=clock() + CLOSING_HOLD, hold=uuid.uuid4().hex)


def held_while_closing(store: Store, slot: int, clock: Clock = time.time) -> bool:
    held = standing(store, slot)
    return held.state == REFILLING and held.deadline > clock()


def let_go_of_refill(store: Store, hold: Refill) -> bool:
    return swap(store, hold, Refill(slot=hold.slot, wargame=hold.wargame))


def swap(store: Store, expected: Refill, fresh: Refill) -> bool:
    with _guarded(store):
        if standing(store, expected.slot) != expected:
            return False
        store.put(fresh)
        return True


def building(clock: Clock, slot: int, wargame: str, wait: float = WAIT, replaced: tuple[str, ...] = ()) -> Refill:
    return Refill(slot=slot, state=BUILDING, wargame=wargame, replaced=tuple(replaced), deadline=clock() + wait)


def removing(clock: Clock, slot: int, reason: str = "") -> Refill:
    return Refill(slot=slot, state=DELETING, deadline=clock(), reason=reason)


def retry_after(tries: int) -> float:
    return min(DELETE_RETRY_MOST, DELETE_RETRY_FIRST * 2 ** max(0, tries - 1))


def retried(refill: Refill, clock: Clock, reason: str) -> Refill:
    tries = refill.tries + 1
    return replace(refill, state=DELETING, deadline=clock() + retry_after(tries), tries=tries, reason=reason)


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
        said = str(exc) or type(exc).__name__
        refill = retried(started, clock, said) if started.state == DELETING else replace(
            started, state=FAILED, reason=said)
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
    if clock() >= refill.deadline and adapter.teardown_slot():
        refill = retried(refill, clock, f"slot {refill.slot}'s stack was asked to be deleted")
    if not adapter.has_stack():
        return Refill(slot=refill.slot)
    return refill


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
