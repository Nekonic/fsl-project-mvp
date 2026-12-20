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
    def __init__(self, slot=1, plans=(), configure=(), settles=()):
        self.slot = slot
        self.plans = list(plans)
        self.configure = list(configure)
        self.settles = list(settles)
        self.ensured, self.configured, self.held, self.done = [], 0, [], []

    def ensure_slot(self, wargame=""):
        self.ensured.append(wargame)
        self.done.append("read")
        step = self.plans.pop(0) if len(self.plans) > 1 else self.plans[0]
        if isinstance(step, Exception):
            raise step
        return step

    def configure_slot(self):
        self.configured += 1
        self.done.append("configure")
        step = self.configure.pop(0) if self.configure else None
        if isinstance(step, Exception):
            raise step
        return []

    def settled(self, plan, seconds):
        self.held.append(seconds)
        self.done.append("wait")
        return self.settles.pop(0) if self.settles else plan


ACTIVE = Plan(standing=(("cr-slot-1-kali", "s1", "ACTIVE"),), stack_id="new")
OLD = Plan(standing=(("cr-slot-1-kali", "s0", "ACTIVE"),), stack_id="old")
BUILDING = Plan(standing=(("cr-slot-1-kali", "s1", "BUILD"),), stack_id="new")


def target(status, stack="ahead"):
    return Plan(standing=(("cr-slot-1-kali", "s1", "ACTIVE"), ("cr-slot-1-target", "s2", status)), stack_id=stack,
                stack=COMPLETE)


SETTING_UP = target("SETTING_UP")
SET_UP = target("ACTIVE")


@pytest.fixture(params=["memory", "files"])
def store(request, tmp_path):
    return MemoryStore() if request.param == "memory" else slot_builds.FileStore(tmp_path / "slot-builds")


def build_started(store, clock, slot: int = 1, wargame: str = "", replaced: tuple[str, ...] = (),
                  wait: float = slot_builds.WAIT) -> None:
    assert slot_builds.start(store, clock, slot, wargame, replaced)
    slot_builds.started(store, clock, slot, wait=wait)


def test_a_slot_being_built_is_built_one_advance_at_a_time_until_its_new_stack_is_set_up(store):
    clock, slot = Clock(), Slot(plans=[OLD, BUILDING, ACTIVE])

    build_started(store, clock, 1, "w1", replaced=("old",))
    assert slot_builds.advance(store, clock, slot).state == slot_builds.BUILDING
    assert slot_builds.advance(store, clock, slot).state == slot_builds.BUILDING
    done = slot_builds.advance(store, clock, slot)

    assert done.state == slot_builds.IDLE and slot.configured == 1
    assert slot.ensured == ["w1", "w1", "w1"]
    assert slot_builds.owed(store) == []


@pytest.mark.parametrize("state", [slot_builds.STARTING, slot_builds.BUILDING, slot_builds.CONFIGURING, slot_builds.DELETING,
                                   slot_builds.REFILLING])
def test_a_build_does_not_start_on_a_slot_whose_build_is_under_way(store, state):
    clock = Clock()
    store.put(slot_builds.SlotBuild(slot=1, state=state, wargame="w1", replaced=("old",), deadline=clock.now + 60,
                            reason="", hold="h1" if state == slot_builds.REFILLING else ""))
    before = slot_builds.standing(store, 1)

    assert slot_builds.start(store, clock, 1, "w2") is None
    assert slot_builds.standing(store, 1) == before


def test_a_slot_a_press_is_starting_is_owed_nothing_until_the_start_hold_runs_out(store):
    clock = Clock()
    assert slot_builds.start(store, clock, 1, "w1")

    assert slot_builds.owed(store, clock) == []
    clock.now += slot_builds.START_HOLD - 1
    assert slot_builds.owed(store, clock) == []
    clock.now += 2
    assert [(one.slot, one.state) for one in slot_builds.owed(store, clock)] == [(1, slot_builds.STARTING)]


def test_an_unreachable_cloud_is_waited_for_until_the_deadline(store):
    clock, slot = Clock(), Slot(plans=[RangeUnavailable("keystone down")])
    build_started(store, clock, wait=60)

    assert slot_builds.advance(store, clock, slot).state == slot_builds.BUILDING
    clock.now += 61
    gave_up = slot_builds.advance(store, clock, slot)

    assert gave_up.state == slot_builds.FAILED and "in time" in gave_up.reason


def test_configure_is_retried_while_the_slot_is_unreachable_then_succeeds(store):
    clock, slot = Clock(), Slot(plans=[ACTIVE], configure=[RangeUnavailable("ssh refused")])
    build_started(store, clock)

    assert slot_builds.advance(store, clock, slot).state == slot_builds.CONFIGURING
    assert slot_builds.advance(store, clock, slot).state == slot_builds.IDLE
    assert slot.configured == 2


def test_once_the_other_boxes_said_ready_the_slot_is_configured_then_a_wait_on_the_target_ends_the_build_with_no_read_after_it(
        store):
    clock, slot = Clock(), Slot(plans=[SETTING_UP], settles=[SET_UP])
    build_started(store, clock, 1, "w1")

    done = slot_builds.advance(store, clock, slot, wait=30.0)

    assert done.state == slot_builds.IDLE and slot_builds.standing(store, 1).state == slot_builds.IDLE
    assert slot.done == ["read", "configure", "wait"], (
        "the target's ready file was followed by OpenStack reads and the configuration, 1.56-4.70 s in loop 3")
    assert slot.held == [slot_builds.TARGET_HOLD]


def test_a_wait_that_ends_with_the_target_still_setting_up_leaves_the_build_waiting_configured_once(store):
    holds = int(30.0 / slot_builds.TARGET_HOLD)
    clock, slot = Clock(), Slot(plans=[SETTING_UP], settles=[SETTING_UP] * holds + [SET_UP])
    build_started(store, clock, 1, "w1")

    first = slot_builds.advance(store, clock, slot, wait=30.0)
    second = slot_builds.advance(store, clock, slot, wait=30.0)

    assert first.state == slot_builds.BUILDING and first.stood
    assert second.state == slot_builds.IDLE
    assert slot.configured == 1 and slot.held == [slot_builds.TARGET_HOLD] * (holds + 1)
    assert sum(slot.held[:holds]) == 30.0, "one step still waits up to its whole wait for the target"


def test_a_range_returned_while_its_build_configures_ahead_has_its_target_waited_on_no_more(store):
    clock = Clock()

    class ReturnedWhileConfiguring(Slot):
        def configure_slot(self):
            assert slot_builds.hold_for_close(store, 1, clock)
            return super().configure_slot()

    build_started(store, clock, 1, "w1")
    slot = ReturnedWhileConfiguring(plans=[SETTING_UP], settles=[SET_UP])

    done = slot_builds.advance(store, clock, slot, wait=30.0)

    assert done.state == slot_builds.REFILLING and slot_builds.standing(store, 1) == done
    assert slot.held == [], (
        "on 12-20 a range returned while its build configured ahead had its target waited on 0.75 s after the close")


def test_a_range_returned_during_a_wait_on_its_target_is_waited_on_one_short_hold_at_most(store):
    clock = Clock()

    class ReturnedWhileWaiting(Slot):
        def settled(self, plan, seconds):
            slot_builds.hold_for_close(store, 1, clock)
            return super().settled(plan, seconds)

    build_started(store, clock, 1, "w1")
    slot = ReturnedWhileWaiting(plans=[SETTING_UP])

    done = slot_builds.advance(store, clock, slot, wait=30.0)

    assert done.state == slot_builds.REFILLING
    assert slot.held == [slot_builds.TARGET_HOLD] and slot_builds.TARGET_HOLD <= 5.0, (
        "a wait held through the return keeps the slot's next step, its delete, queued behind it")


def test_nothing_is_configured_or_waited_on_before_the_other_boxes_said_ready(store):
    clock, slot = Clock(), Slot(plans=[SETTING_UP])
    build_started(store, clock, 1, "w1")

    assert slot_builds.advance(store, clock, slot).state == slot_builds.BUILDING
    assert slot.configured == 0 and slot.held == []


def test_a_target_that_says_failed_during_the_wait_fails_the_build(store):
    clock, slot = Clock(), Slot(plans=[SETTING_UP], settles=[target("SETUP_FAILED")])
    build_started(store, clock, 1, "w1")

    failed = slot_builds.advance(store, clock, slot, wait=30.0)

    assert failed.state == slot_builds.FAILED and "cr-slot-1-target did not set up" in failed.reason


def test_a_slot_unreachable_for_its_configuration_before_the_target_is_set_up_is_configured_after_it(store):
    clock = Clock()
    slot = Slot(plans=[SETTING_UP], configure=[RangeUnavailable("ssh refused")], settles=[SET_UP])
    build_started(store, clock, 1, "w1")

    assert slot_builds.advance(store, clock, slot, wait=30.0).state == slot_builds.IDLE
    assert slot.done == ["read", "configure", "wait", "configure"]


def test_a_configuration_that_fails_before_the_target_is_set_up_fails_the_build_with_no_wait(store):
    clock = Clock()
    slot = Slot(plans=[SETTING_UP], configure=[Drifted("baseline rules did not load")], settles=[SET_UP])
    build_started(store, clock, 1, "w1")

    failed = slot_builds.advance(store, clock, slot, wait=30.0)

    assert failed.state == slot_builds.FAILED and "baseline rules" in failed.reason and slot.held == []


def test_a_stack_other_than_the_one_configured_ahead_is_configured_again(store):
    clock, slot = Clock(), Slot(plans=[SETTING_UP, target("ACTIVE", stack="newer")], settles=[SETTING_UP])
    build_started(store, clock, 1, "w1")

    assert slot_builds.advance(store, clock, slot, wait=30.0).state == slot_builds.BUILDING
    assert slot_builds.advance(store, clock, slot, wait=30.0).state == slot_builds.IDLE
    assert slot.configured == 2


@pytest.mark.parametrize("plan, configure, said", [
    (Plan(standing=(("k", "s", "ACTIVE"),), failures=("cr-slot-1-target failed its setup",)), [], "failed its setup"),
    (ACTIVE, [Drifted("baseline rules did not load")], "baseline rules"),
    (ACTIVE, [KeyError("rules")], "rules"),
])
def test_a_slot_that_cannot_be_built_fails_with_the_reason(store, plan, configure, said):
    clock = Clock()
    build_started(store, clock)

    failed = slot_builds.advance(store, clock, Slot(plans=[plan], configure=configure))

    assert failed.state == slot_builds.FAILED and said in failed.reason
    assert slot_builds.standing(store, 1).shown() == {"state": "failed", "reason": failed.reason}


def test_an_idle_slot_advances_to_nothing(store):
    slot = Slot(plans=[ACTIVE])

    assert slot_builds.advance(store, Clock(), slot) == slot_builds.SlotBuild(slot=1)
    assert slot.ensured == []


def test_the_file_store_survives_a_restart(tmp_path):
    clock = Clock()
    build_started(slot_builds.FileStore(tmp_path), clock, 3, "w2", replaced=("a", "b"))

    again = slot_builds.FileStore(tmp_path)

    assert again.slots() == [3]
    assert slot_builds.standing(again, 3) == slot_builds.SlotBuild(slot=3, state=slot_builds.BUILDING, wargame="w2",
                                                      replaced=("a", "b"), deadline=clock.now + slot_builds.WAIT)


def test_a_slot_emptied_while_its_build_step_runs_stays_empty(store):
    clock = Clock()

    class EmptiedMeanwhile(Slot):
        def ensure_slot(self, wargame=""):
            slot_builds.release(store, 1)
            return super().ensure_slot(wargame)

    build_started(store, clock, 1, "w1", replaced=("old",))

    assert slot_builds.advance(store, clock, EmptiedMeanwhile(plans=[BUILDING])).state == slot_builds.IDLE
    assert slot_builds.owed(store) == []


def test_a_slot_held_while_its_range_is_returned_is_held_only_until_the_hold_runs_out(store):
    clock = Clock()
    assert slot_builds.hold_for_close(store, 1, clock)

    assert slot_builds.held_while_closing(store, 1, clock)
    clock.now += slot_builds.CLOSING_HOLD + 1
    assert not slot_builds.held_while_closing(store, 1, clock)
    assert not slot_builds.held_while_closing(store, 2, clock)


def test_a_hold_taken_over_is_let_go_only_by_its_new_holder(store):
    clock = Clock()
    first = slot_builds.hold_for_close(store, 1, clock)
    taken = slot_builds.renewed(clock, first)
    assert slot_builds.swap(store, first, taken) and taken.hold != first.hold

    assert slot_builds.let_go_of_close_hold(store, first) is False and slot_builds.standing(store, 1) == taken
    assert slot_builds.let_go_of_close_hold(store, taken) and slot_builds.standing(store, 1).state == slot_builds.IDLE


def test_a_slot_held_for_its_reset_is_not_ready_not_rebuilt_and_shown_running(store):
    assert slot_builds.hold_for_close(store, 1)
    assert slot_builds.hold_for_close(store, 1) is None

    assert slot_builds.standing(store, 1).state == slot_builds.REFILLING and slot_builds.owed(store) == []
    assert slot_builds.standing(store, 1).shown()["state"] == "running"


class Deleting:
    def __init__(self, deletes=()):
        self.slot = 1
        self.deletes = list(deletes)
        self.stands = True

    def teardown_slot(self):
        step = self.deletes.pop(0) if self.deletes else []
        if isinstance(step, Exception):
            raise step
        return step

    def has_stack(self):
        return self.stands


ASKED = [("stack", "s1")]


def test_a_delete_that_does_not_finish_is_asked_again_with_a_growing_wait_until_heat_shows_no_stack(store):
    clock, slot = Clock(), Deleting(deletes=[ASKED, RangeUnavailable("heat timed out"), ASKED])
    store.put(slot_builds.removing(clock, 1))

    first = slot_builds.advance(store, clock, slot)
    assert first.state == slot_builds.DELETING and first.deadline == clock.now + slot_builds.DELETE_RETRY_FIRST
    clock.now += slot_builds.DELETE_RETRY_FIRST - 1
    assert slot_builds.advance(store, clock, slot) == first and len(slot.deletes) == 2
    clock.now += 1
    unanswered = slot_builds.advance(store, clock, slot)
    assert unanswered.state == slot_builds.DELETING and unanswered.reason == "heat timed out"
    assert unanswered.deadline == clock.now + 2 * slot_builds.DELETE_RETRY_FIRST
    clock.now = unanswered.deadline
    again = slot_builds.advance(store, clock, slot)
    assert again.state == slot_builds.DELETING and again.deadline == clock.now + 4 * slot_builds.DELETE_RETRY_FIRST
    assert [one.slot for one in slot_builds.owed(store, clock)] == [1]

    slot.stands = False
    assert slot_builds.advance(store, clock, slot) == slot_builds.SlotBuild(slot=1)


def test_a_delete_heat_is_still_running_is_watched_at_each_advance_without_asking_again(store):
    clock, slot = Clock(), Deleting(deletes=[[], []])
    store.put(slot_builds.removing(clock, 1))

    watched = slot_builds.advance(store, clock, slot)

    assert watched == slot_builds.removing(clock, 1) and watched.tries == 0
    slot.stands = False
    assert slot_builds.advance(store, clock, slot).state == slot_builds.IDLE


def test_the_wait_between_delete_retries_stops_growing_at_its_ceiling():
    assert [slot_builds.retry_after(tries) for tries in (1, 2, 3)] == [
        slot_builds.DELETE_RETRY_FIRST, 2 * slot_builds.DELETE_RETRY_FIRST, 4 * slot_builds.DELETE_RETRY_FIRST]
    assert slot_builds.retry_after(40) == slot_builds.DELETE_RETRY_MOST


def test_a_start_whose_allocation_was_not_saved_is_undone_to_what_stood_before(store):
    clock = Clock()
    store.put(slot_builds.SlotBuild(slot=1, state=slot_builds.FAILED, wargame="w1", reason="slot 1 was not set up in time"))
    before = slot_builds.standing(store, 1)

    begun = slot_builds.start(store, clock, 1, "w1")
    assert slot_builds.standing(store, 1).state == slot_builds.STARTING

    assert slot_builds.unstart(store, begun) and slot_builds.standing(store, 1) == before
