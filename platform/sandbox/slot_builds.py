from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Protocol

from sandbox import pool
from sandbox.runner import Drifted, RangeUnavailable
from sandbox.stack_plan import SITE_WAIT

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
STOOD_WAIT = SITE_WAIT + 120.0
CLOSING_HOLD = 600.0
START_HOLD = 120.0
DELETE_RETRY_FIRST = 30.0
DELETE_RETRY_MOST = 600.0
TARGET_HOLD = 5.0

Clock = Callable[[], float]


@dataclass(frozen=True)
class SlotBuild:
    slot: int
    state: str = IDLE
    wargame: str = ""
    replaced: tuple[str, ...] = ()
    deadline: float = 0.0
    reason: str = ""
    hold: str = ""
    tries: int = 0
    stood: bool = False
    failure: str = field(default="", compare=False)

    @property
    def running(self) -> bool:
        return self.state in RUNNING

    @property
    def busy(self) -> bool:
        return self.running or self.state in (REFILLING, DELETING)

    def shown(self) -> dict:
        state = "running" if self.running else "deleting" if self.busy else self.state
        return {"state": state,
                "reason": self.reason if self.state == FAILED else self.failure}


class Store(Protocol):
    def get(self, slot: int) -> SlotBuild | None:
        ...

    def put(self, build: SlotBuild) -> None:
        ...

    def slots(self) -> list[int]:
        ...


class FileStore:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def _path(self, slot: int) -> Path:
        return self.directory / f"slot-{int(slot)}.json"

    def _failure_path(self, slot: int) -> Path:
        return self.directory / f"failure-{int(slot)}.txt"

    def get(self, slot: int) -> SlotBuild | None:
        try:
            held = json.loads(self._path(slot).read_text())
        except (OSError, ValueError):
            return None
        said = self._failure_path(slot)
        return SlotBuild(**{**held, "replaced": tuple(held.get("replaced") or ()),
                            "failure": said.read_text() if said.exists() else ""})

    def put(self, build: SlotBuild) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        held = asdict(build)
        self._replaced(self._failure_path(build.slot), held.pop("failure"))
        self._replaced(self._path(build.slot), json.dumps(held))

    def _replaced(self, target: Path, text: str) -> None:
        fresh = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}")
        fresh.write_text(text)
        fresh.replace(target)

    def slots(self) -> list[int]:
        if not self.directory.is_dir():
            return []
        return sorted(int(path.stem.removeprefix("slot-")) for path in self.directory.glob("slot-*.json"))


_claiming = threading.Lock()
configured_ahead: dict[int, str] = {}


@contextmanager
def _guarded(store: Store) -> Iterator[None]:
    with _claiming:
        yield


def standing(store: Store, slot: int) -> SlotBuild:
    return store.get(slot) or SlotBuild(slot=slot)


def _written(store: Store, build: SlotBuild, built: bool = False) -> None:
    store.put(replace(build, failure="" if built else standing(store, build.slot).shown()["reason"]))


def failed(build: SlotBuild, said: str) -> SlotBuild:
    return replace(build, state=FAILED, reason=f"{build.wargame}: {said}")


def owed(store: Store, clock: Clock = time.time) -> list[SlotBuild]:
    return [build for slot in store.slots() if (build := standing(store, slot)).state in OWED
            and not (build.state == STARTING and build.deadline > clock())]


@dataclass(frozen=True)
class Started:
    before: SlotBuild
    written: SlotBuild


def start(store: Store, clock: Clock, slot: int, wargame: str, replaced: tuple[str, ...] = ()) -> Started | None:
    with _guarded(store):
        before = standing(store, slot)
        if before.state not in (IDLE, FAILED):
            return None
        written = SlotBuild(slot=slot, state=STARTING, wargame=wargame, replaced=tuple(replaced),
                         deadline=clock() + START_HOLD)
        _written(store, written)
        return Started(before=before, written=written)


def unstart(store: Store, begun: Started) -> bool:
    return swap(store, begun.written, begun.before)


def started(store: Store, clock: Clock, slot: int, wait: float = WAIT, replaced: tuple[str, ...] = ()) -> None:
    with _guarded(store):
        held = standing(store, slot)
        if held.state == STARTING:
            _written(store, replace(held, state=BUILDING, deadline=clock() + wait,
                                    replaced=held.replaced + tuple(replaced)))


def hold_for_close(store: Store, slot: int, clock: Clock = time.time) -> SlotBuild | None:
    with _guarded(store):
        held = standing(store, slot)
        if held.state not in (IDLE, FAILED) and not held.running:
            return None
        hold = SlotBuild(slot=slot, state=REFILLING, wargame=held.wargame, deadline=clock() + CLOSING_HOLD,
                      hold=uuid.uuid4().hex)
        _written(store, hold)
        return hold


def renewed(clock: Clock, hold: SlotBuild) -> SlotBuild:
    return replace(hold, deadline=clock() + CLOSING_HOLD, hold=uuid.uuid4().hex)


def held_while_closing(store: Store, slot: int, clock: Clock = time.time) -> bool:
    held = standing(store, slot)
    return held.state == REFILLING and held.deadline > clock()


def let_go_of_close_hold(store: Store, hold: SlotBuild) -> bool:
    return swap(store, hold, SlotBuild(slot=hold.slot, wargame=hold.wargame))


def swap(store: Store, expected: SlotBuild, fresh: SlotBuild) -> bool:
    with _guarded(store):
        if standing(store, expected.slot) != expected:
            return False
        _written(store, fresh)
        return True


def building(clock: Clock, slot: int, wargame: str, wait: float = WAIT, replaced: tuple[str, ...] = ()) -> SlotBuild:
    return SlotBuild(slot=slot, state=BUILDING, wargame=wargame, replaced=tuple(replaced), deadline=clock() + wait)


def removing(clock: Clock, slot: int, reason: str = "") -> SlotBuild:
    return SlotBuild(slot=slot, state=DELETING, deadline=clock(), reason=reason)


def retry_after(tries: int) -> float:
    return min(DELETE_RETRY_MOST, DELETE_RETRY_FIRST * 2 ** max(0, tries - 1))


def retried(build: SlotBuild, clock: Clock, reason: str) -> SlotBuild:
    tries = build.tries + 1
    return replace(build, state=DELETING, deadline=clock() + retry_after(tries), tries=tries, reason=reason)


def release(store: Store, slot: int) -> None:
    with _guarded(store):
        _written(store, SlotBuild(slot=slot))


def advance(store: Store, clock: Clock, adapter, wait: float = 0.0) -> SlotBuild:
    started = standing(store, adapter.slot)
    if started.state not in OWED:
        return started
    try:
        build = _deleted(started, clock, adapter) if started.state == DELETING else _stepped(
            replace(started, state=BUILDING, deadline=clock() + WAIT) if started.state == STARTING else started,
            clock, adapter, wait, lambda: standing(store, adapter.slot) == started)
    except Exception as exc:
        said = str(exc) or type(exc).__name__
        build = retried(started, clock, said) if started.state == DELETING else failed(started, said)
    with _guarded(store):
        now = standing(store, adapter.slot)
        if now != started:
            return now
        _written(store, build, built=started.running and build.state == IDLE)
    return build


def _stepped(build: SlotBuild, clock: Clock, adapter, wait: float = 0.0,
             unchanged: Callable[[], bool] = lambda: True) -> SlotBuild:
    if build.state == BUILDING:
        plan = _planned(build, adapter)
        if wait and plan is not None and plan.setting_up and unchanged():
            _configured_ahead(build.slot, plan.stack_id, adapter)
            plan = _held_until_set_up(plan, adapter, wait, unchanged)
        if plan is None or not (plan.active or plan.stack == pool.COMPLETE):
            return _waiting(replace(build, stood=False), clock,
                            f"slot {build.slot}'s stack was not created and set up in time")
        build = _stands(build, clock)
        if not plan.active:
            silent = ", ".join(name for name, _, status in plan.standing if status != pool.ACTIVE)
            return _waiting(build, clock, f"{silent or 'the stack'} did not set up in time")
        if configured_ahead.pop(build.slot, None) == plan.stack_id:
            return SlotBuild(slot=build.slot, wargame=build.wargame)
        build = replace(build, state=CONFIGURING)
    try:
        adapter.configure_slot()
    except RangeUnavailable as exc:
        return _waiting(build, clock, f"slot {build.slot} was not set up in time: {exc}")
    return SlotBuild(slot=build.slot, wargame=build.wargame)


def _stands(build: SlotBuild, clock: Clock) -> SlotBuild:
    return build if build.stood else replace(build, stood=True, deadline=min(build.deadline, clock() + STOOD_WAIT))


def _deleted(build: SlotBuild, clock: Clock, adapter) -> SlotBuild:
    if clock() >= build.deadline and adapter.teardown_slot():
        build = retried(build, clock, f"slot {build.slot}'s stack was asked to be deleted")
    if not adapter.has_stack():
        return SlotBuild(slot=build.slot)
    return build


def _held_until_set_up(plan: pool.Plan, adapter, wait: float, unchanged: Callable[[], bool]) -> pool.Plan:
    left = wait
    while left > 0 and plan.setting_up and unchanged():
        hold = min(TARGET_HOLD, left)
        plan = _set_up_or_refused(adapter.settled(plan, hold))
        left -= hold
    return plan


def _configured_ahead(slot: int, stack_id: str, adapter) -> None:
    if configured_ahead.get(slot) == stack_id:
        return
    try:
        adapter.configure_slot()
    except RangeUnavailable:
        return
    configured_ahead[slot] = stack_id


def _planned(build: SlotBuild, adapter) -> pool.Plan | None:
    try:
        plan = adapter.ensure_slot(wargame=build.wargame)
    except RangeUnavailable:
        return None
    if plan.stack_id in build.replaced:
        return None
    if plan.failures:
        raise Drifted("; ".join(plan.failures))
    return _set_up_or_refused(plan)


def _set_up_or_refused(plan: pool.Plan) -> pool.Plan:
    told = dict(plan.told)
    unset = [f"{name}: {told.get(name) or 'did not set up'}" for name, _, status in plan.standing
             if status == pool.SETUP_FAILED]
    if unset:
        raise Drifted("; ".join(unset))
    return plan


def _waiting(build: SlotBuild, clock: Clock, gave_up: str) -> SlotBuild:
    if clock() >= build.deadline:
        return failed(build, gave_up)
    return build
