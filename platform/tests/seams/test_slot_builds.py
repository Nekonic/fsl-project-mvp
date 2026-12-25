import json

import pytest

from sandbox import slot_builds
from sandbox.pool import COMPLETE, Plan
from sandbox.runner import Drifted, RangeUnavailable
from testing.fakes import MemoryStore


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Slot:
    slot = 1

    def __init__(self, plans, configure=(), settles=()):
        self.plans, self.configures, self.settles, self.done = list(plans), list(configure), list(settles), []

    def step(self, name, steps, otherwise=None):
        self.done.append(name)
        step = steps.pop(0) if steps else otherwise
        if isinstance(step, Exception):
            raise step
        return step

    def ensure_slot(self, wargame=""):
        return self.step(f"read {wargame}", self.plans if len(self.plans) > 1 else self.plans[:1])

    def configure_slot(self):
        return self.step("configure", self.configures)

    def settled(self, plan, seconds):
        assert seconds == slot_builds.TARGET_HOLD <= 5.0, "a slot returned meanwhile waits for at most one short hold"
        return self.step("wait", self.settles, plan)


def plan(status, stack="new", **given):
    return Plan(standing=(("cr-slot-1-kali", "s1", "ACTIVE"), ("cr-slot-1-target", "s2", status)), stack_id=stack,
                stack=COMPLETE, **given)


SET_UP, SETTING_UP = plan("ACTIVE"), plan("SETTING_UP")
READ, CONFIGURE, HOLD = "read w1", "configure", "wait"


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture(params=["memory", "files"])
def store(request, tmp_path, clock):
    held = MemoryStore() if request.param == "memory" else slot_builds.FileStore(tmp_path / "slot-builds")
    held.put(slot_builds.SlotBuild(slot=2, state=slot_builds.CONFIGURING, wargame="w2", deadline=clock.now + 1800))
    yield held
    assert held.get(2).state == slot_builds.CONFIGURING and held.get(2).wargame == "w2", "slot 2's build is its own"


def building(store, clock, **given):
    assert slot_builds.start(store, clock, 1, "w1", given.pop("replaced", ()))
    slot_builds.started(store, clock, 1, **given)


def test_a_build_goes_on_one_step_at_a_time_until_its_new_stack_not_the_replaced_one_is_configured(store, clock):
    slot = Slot([plan("ACTIVE", "old"), plan("BUILD"), SET_UP], configure=[RangeUnavailable("ssh refused")])
    building(store, clock, replaced=("old",))

    states = [slot_builds.advance(store, clock, slot).state for _ in range(4)]

    assert states == [slot_builds.BUILDING, slot_builds.BUILDING, slot_builds.CONFIGURING, slot_builds.IDLE]
    assert slot.done == [READ, READ, READ, CONFIGURE, CONFIGURE]
    assert [build.slot for build in slot_builds.owed(store, clock)] == [2]
    assert slot_builds.advance(store, clock, slot) == slot_builds.SlotBuild(slot=1, wargame="w1") and len(slot.done) == 5


@pytest.mark.parametrize("state", [slot_builds.STARTING, slot_builds.BUILDING, slot_builds.CONFIGURING,
                                   slot_builds.DELETING, slot_builds.REFILLING])
def test_a_build_does_not_start_on_a_slot_whose_build_is_under_way(store, clock, state):
    before = slot_builds.SlotBuild(slot=1, state=state, wargame="w1", deadline=clock.now + 60)
    store.put(before)

    assert slot_builds.start(store, clock, 1, "w2") is None and store.get(1) == before


def test_a_start_is_left_to_the_press_that_made_it_until_its_hold_runs_out_and_can_be_undone(store, clock):
    before = slot_builds.SlotBuild(slot=1, state=slot_builds.FAILED, wargame="w1", reason="not set up in time")
    store.put(before)

    begun = slot_builds.start(store, clock, 1, "w1")

    assert [build.slot for build in slot_builds.owed(store, clock)] == [2]
    clock.now += slot_builds.START_HOLD
    assert [build.slot for build in slot_builds.owed(store, clock)] == [1, 2]
    assert slot_builds.unstart(store, begun) and store.get(1) == before


@pytest.mark.parametrize("plans, configure, settles, waits, done, state", [
    ([SETTING_UP], [], [SET_UP], 1, [READ, CONFIGURE, HOLD], slot_builds.IDLE),
    ([SETTING_UP], [], [SETTING_UP] * 6 + [SET_UP], 2, [READ, CONFIGURE, *[HOLD] * 6, READ, HOLD], slot_builds.IDLE),
    ([SETTING_UP], [RangeUnavailable("ssh refused")], [SET_UP], 1, [READ, CONFIGURE, HOLD, CONFIGURE], slot_builds.IDLE),
    ([SETTING_UP, plan("ACTIVE", "newer")], [], [], 2, [READ, CONFIGURE, *[HOLD] * 6, READ, CONFIGURE], slot_builds.IDLE),
    ([SETTING_UP], [], [plan("SETUP_FAILED")], 1, [READ, CONFIGURE, HOLD], slot_builds.FAILED),
    ([SETTING_UP], [Drifted("baseline rules did not load")], [], 1, [READ, CONFIGURE], slot_builds.FAILED),
], ids=["then ready", "past one step's 30 s", "unreachable at first", "another stack", "target failed", "rules refused"])
def test_the_other_boxes_are_configured_while_the_target_sets_up_and_the_build_ends_as_soon_as_it_has(
        store, clock, plans, configure, settles, waits, done, state):
    slot = Slot(plans, configure, settles)
    building(store, clock)

    for _ in range(waits):
        ended = slot_builds.advance(store, clock, slot, wait=30.0)

    assert (ended.state, slot.done) == (state, done)


def test_a_step_that_does_not_wait_configures_nothing_before_the_target_is_set_up(store, clock):
    slot = Slot([SETTING_UP])
    building(store, clock)

    waiting = slot_builds.advance(store, clock, slot)

    assert (waiting.state, waiting.stood, slot.done) == (slot_builds.BUILDING, True, [READ])


def returned(store, clock):
    slot_builds.hold_for_close(store, 1, clock)


def emptied(store, clock):
    slot_builds.release(store, 1)


@pytest.mark.parametrize("during, meanwhile, state", [
    ("ensure_slot", returned, slot_builds.REFILLING), ("configure_slot", returned, slot_builds.REFILLING),
    ("settled", returned, slot_builds.REFILLING), ("ensure_slot", emptied, slot_builds.IDLE)])
def test_a_slot_returned_or_emptied_while_its_build_steps_stays_so_and_is_waited_on_no_more(
        store, clock, monkeypatch, during, meanwhile, state):
    slot = Slot([SETTING_UP], settles=[SETTING_UP])
    stepped = getattr(slot, during)
    monkeypatch.setattr(slot, during, lambda *given, **named: (
        meanwhile(store, clock), stepped(*given, **named))[1])
    building(store, clock)

    assert slot_builds.advance(store, clock, slot, wait=30.0).state == state == store.get(1).state
    assert slot.done.count(HOLD) == (during == "settled")


@pytest.mark.parametrize("plans, configure, late, said", [
    ([plan("ACTIVE", failures=("cr-slot-1-target failed its setup",))], [], 0, "failed its setup"),
    ([SET_UP], [Drifted("baseline rules did not load")], 0, "baseline rules"), ([SET_UP], [KeyError("rules")], 0, "rules"),
    ([RangeUnavailable("keystone down")], [], 61, "in time"), ([plan("BUILD")], [], 61, "in time"),
    ([SET_UP], [RangeUnavailable("ssh refused")] * 2, 61, "ssh refused")])
def test_a_build_that_cannot_finish_or_runs_out_of_time_fails_with_the_reason_staff_see(
        store, clock, plans, configure, late, said):
    slot = Slot(plans, configure)
    building(store, clock, wait=60)
    if late:
        assert slot_builds.advance(store, clock, slot).running
        clock.now += late

    failed = slot_builds.advance(store, clock, slot)

    assert said in failed.reason and store.get(1).shown() == {"state": "failed", "reason": failed.reason}


def test_a_box_that_stays_silent_ends_the_build_twelve_minutes_after_its_stack_stands_not_after_thirty(store, clock):
    slot = Slot([plan("SETTING_UP", "old"), plan("BUILD"), SETTING_UP])
    building(store, clock, replaced=("old",))
    slot_builds.advance(store, clock, slot)
    clock.now += 300

    states = [slot_builds.advance(store, clock, slot).state for _ in range(2)]
    clock.now += slot_builds.STOOD_WAIT - 1
    states.append(slot_builds.advance(store, clock, slot).state)
    clock.now += 1

    assert slot_builds.STOOD_WAIT == 720 and states == [slot_builds.BUILDING] * 3
    assert slot_builds.advance(store, clock, slot).reason == "w1: cr-slot-1-target did not set up in time"


def test_why_the_last_build_failed_is_shown_until_a_build_ends_well(store, clock):
    said = "cr-slot-1-target: 10.0.0.9:80 did not answer"
    building(store, clock)
    slot_builds.advance(store, clock, Slot([plan("SETUP_FAILED", told=(("cr-slot-1-target", said.partition(": ")[2]),))]))
    shown = [store.get(1).shown()]

    slot_builds.release(store, 1)
    shown.append(store.get(1).shown())
    building(store, clock)
    shown.append(store.get(1).shown())
    slot_builds.advance(store, clock, Slot([SET_UP]))

    assert shown == [{"state": state, "reason": f"w1: {said}"} for state in ("failed", "idle", "running")]
    assert store.get(1).shown() == {"state": "idle", "reason": ""}


def test_a_slot_held_while_its_range_is_returned_is_nobody_else_s_until_the_hold_runs_out(store, clock):
    first = slot_builds.hold_for_close(store, 1, clock)
    assert slot_builds.held_while_closing(store, 1, clock) and not slot_builds.held_while_closing(store, 2, clock)
    assert slot_builds.hold_for_close(store, 1, clock) is None and store.get(1).shown()["state"] == "deleting"
    assert [build.slot for build in slot_builds.owed(store, clock)] == [2]

    clock.now += slot_builds.CLOSING_HOLD
    assert not slot_builds.held_while_closing(store, 1, clock)
    taken = slot_builds.renewed(clock, first)
    assert slot_builds.swap(store, first, taken)
    assert not slot_builds.let_go_of_close_hold(store, first) and store.get(1) == taken
    assert slot_builds.let_go_of_close_hold(store, taken) and store.get(1).state == slot_builds.IDLE


class Deleting:
    slot, stands = 1, True

    def __init__(self, *answers):
        self.answers = list(answers)

    def teardown_slot(self):
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def has_stack(self):
        return self.stands


def test_a_delete_is_asked_again_with_a_growing_wait_until_heat_shows_no_stack(store, clock):
    first, asked = slot_builds.DELETE_RETRY_FIRST, [("stack", "s1")]
    slot = Deleting(asked, RangeUnavailable("heat timed out"), [])
    store.put(slot_builds.removing(clock, 1))

    waits = []
    for _ in range(2):
        held = slot_builds.advance(store, clock, slot)
        waits.append(held.deadline - clock.now)
        clock.now = held.deadline - 1
        assert slot_builds.advance(store, clock, slot) == held, "not asked again before its time"
        clock.now = held.deadline
    assert waits == [first, 2 * first] and held.reason == "heat timed out"
    assert slot_builds.advance(store, clock, slot) == held, "a delete Heat is running is watched, not counted as a try"
    assert 1 in [build.slot for build in slot_builds.owed(store, clock)]

    slot.stands = False
    clock.now -= 1
    assert slot_builds.advance(store, clock, slot) == slot_builds.SlotBuild(slot=1)
    assert slot_builds.retry_after(40) == slot_builds.DELETE_RETRY_MOST


def test_builds_survive_a_restart_of_the_platform(tmp_path, clock):
    for slot, wargame in ((3, "w2"), (4, "w1")):
        slot_builds.start(slot_builds.FileStore(tmp_path), clock, slot, wargame, ("a", "b"))
        slot_builds.started(slot_builds.FileStore(tmp_path), clock, slot, replaced=("c",))

    again = slot_builds.FileStore(tmp_path)

    assert again.slots() == [3, 4]
    assert again.get(3) == slot_builds.SlotBuild(slot=3, state=slot_builds.BUILDING, wargame="w2",
                                                 replaced=("a", "b", "c"), deadline=clock.now + slot_builds.WAIT)


def test_the_reason_a_slot_keeps_stands_beside_its_file_so_the_version_before_still_reads_the_file(tmp_path):
    store = slot_builds.FileStore(tmp_path)

    store.put(slot_builds.SlotBuild(slot=1, wargame="w1", failure="w1: no answer"))

    assert set(json.loads((tmp_path / "slot-1.json").read_text())) == {
        "slot", "state", "wargame", "replaced", "deadline", "reason", "hold", "tries", "stood"}
    assert (store.get(1).failure, store.slots()) == ("w1: no answer", [1])
