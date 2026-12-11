import pytest

from sandbox import refill
from sandbox.pool import Plan
from sandbox.runner import Drifted, RangeUnavailable
from testing.fakes import MemoryStore


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Slot:
    def __init__(self, slot=1, plans=(), configure=()):
        self.slot = slot
        self.plans = list(plans)
        self.configure = list(configure)
        self.ensured, self.configured = [], 0

    def ensure_slot(self, wargame=""):
        self.ensured.append(wargame)
        step = self.plans.pop(0) if len(self.plans) > 1 else self.plans[0]
        if isinstance(step, Exception):
            raise step
        return step

    def configure_slot(self):
        self.configured += 1
        step = self.configure.pop(0) if self.configure else None
        if isinstance(step, Exception):
            raise step
        return []


ACTIVE = Plan(standing=(("cr-slot-1-kali", "s1", "ACTIVE"),), stack_id="new")
OLD = Plan(standing=(("cr-slot-1-kali", "s0", "ACTIVE"),), stack_id="old")
BUILDING = Plan(standing=(("cr-slot-1-kali", "s1", "BUILD"),), stack_id="new")


@pytest.fixture(params=["memory", "files"])
def store(request, tmp_path):
    return MemoryStore() if request.param == "memory" else refill.FileStore(tmp_path / "refill")


def build_started(store, clock, slot: int = 1, wargame: str = "", replaced: tuple[str, ...] = (),
                  wait: float = refill.WAIT) -> None:
    assert refill.start(store, clock, slot, wargame, replaced)
    refill.started(store, clock, slot, wait=wait)


def test_a_slot_being_built_refills_one_advance_at_a_time_until_its_new_stack_is_set_up(store):
    clock, slot = Clock(), Slot(plans=[OLD, BUILDING, ACTIVE])

    build_started(store, clock, 1, "w1", replaced=("old",))
    assert refill.advance(store, clock, slot).state == refill.BUILDING
    assert refill.advance(store, clock, slot).state == refill.BUILDING
    done = refill.advance(store, clock, slot)

    assert done.state == refill.IDLE and slot.configured == 1
    assert slot.ensured == ["w1", "w1", "w1"]
    assert refill.owed(store) == []


@pytest.mark.parametrize("state", [refill.STARTING, refill.BUILDING, refill.CONFIGURING, refill.DELETING,
                                   refill.REFILLING])
def test_a_build_does_not_start_on_a_slot_whose_refill_is_under_way(store, state):
    clock = Clock()
    store.put(refill.Refill(slot=1, state=state, wargame="w1", replaced=("old",), deadline=clock.now + 60,
                            reason="", hold="h1" if state == refill.REFILLING else ""))
    before = refill.standing(store, 1)

    assert refill.start(store, clock, 1, "w2") is None
    assert refill.standing(store, 1) == before


def test_the_refill_worker_leaves_a_slot_a_press_is_starting_until_the_start_hold_runs_out(store):
    clock = Clock()
    assert refill.start(store, clock, 1, "w1")

    assert refill.owed(store, clock) == []
    clock.now += refill.START_HOLD - 1
    assert refill.owed(store, clock) == []
    clock.now += 2
    assert [(one.slot, one.state) for one in refill.owed(store, clock)] == [(1, refill.STARTING)]


def test_an_unreachable_cloud_is_waited_for_until_the_deadline(store):
    clock, slot = Clock(), Slot(plans=[RangeUnavailable("keystone down")])
    build_started(store, clock, wait=60)

    assert refill.advance(store, clock, slot).state == refill.BUILDING
    clock.now += 61
    gave_up = refill.advance(store, clock, slot)

    assert gave_up.state == refill.FAILED and "in time" in gave_up.reason


def test_configure_is_retried_while_the_slot_is_unreachable_then_succeeds(store):
    clock, slot = Clock(), Slot(plans=[ACTIVE], configure=[RangeUnavailable("ssh refused")])
    build_started(store, clock)

    assert refill.advance(store, clock, slot).state == refill.CONFIGURING
    assert refill.advance(store, clock, slot).state == refill.IDLE
    assert slot.configured == 2


@pytest.mark.parametrize("plan, configure, said", [
    (Plan(standing=(("k", "s", "ACTIVE"),), failures=("cr-slot-1-target failed its setup",)), [], "failed its setup"),
    (ACTIVE, [Drifted("baseline rules did not load")], "baseline rules"),
    (ACTIVE, [KeyError("rules")], "rules"),
])
def test_a_slot_that_cannot_be_refilled_fails_with_the_reason(store, plan, configure, said):
    clock = Clock()
    build_started(store, clock)

    failed = refill.advance(store, clock, Slot(plans=[plan], configure=configure))

    assert failed.state == refill.FAILED and said in failed.reason
    assert refill.standing(store, 1).shown() == {"state": "failed", "reason": failed.reason}


def test_an_idle_slot_advances_to_nothing(store):
    slot = Slot(plans=[ACTIVE])

    assert refill.advance(store, Clock(), slot) == refill.Refill(slot=1)
    assert slot.ensured == []


def test_the_file_store_survives_a_restart(tmp_path):
    clock = Clock()
    build_started(refill.FileStore(tmp_path), clock, 3, "w2", replaced=("a", "b"))

    again = refill.FileStore(tmp_path)

    assert again.slots() == [3]
    assert refill.standing(again, 3) == refill.Refill(slot=3, state=refill.BUILDING, wargame="w2",
                                                      replaced=("a", "b"), deadline=clock.now + refill.WAIT)


def test_a_slot_emptied_while_its_refill_step_runs_stays_empty(store):
    clock = Clock()

    class EmptiedMeanwhile(Slot):
        def ensure_slot(self, wargame=""):
            refill.release(store, 1)
            return super().ensure_slot(wargame)

    build_started(store, clock, 1, "w1", replaced=("old",))

    assert refill.advance(store, clock, EmptiedMeanwhile(plans=[BUILDING])).state == refill.IDLE
    assert refill.owed(store) == []


def test_a_slot_held_while_its_range_is_returned_is_held_only_until_the_hold_runs_out(store):
    clock = Clock()
    assert refill.hold_for_refill(store, 1, clock)

    assert refill.held_while_closing(store, 1, clock)
    clock.now += refill.CLOSING_HOLD + 1
    assert not refill.held_while_closing(store, 1, clock)
    assert not refill.held_while_closing(store, 2, clock)


def test_a_hold_taken_over_is_let_go_only_by_its_new_holder(store):
    clock = Clock()
    first = refill.hold_for_refill(store, 1, clock)
    taken = refill.renewed(clock, first)
    assert refill.swap(store, first, taken) and taken.hold != first.hold

    assert refill.let_go_of_refill(store, first) is False and refill.standing(store, 1) == taken
    assert refill.let_go_of_refill(store, taken) and refill.standing(store, 1).state == refill.IDLE


def test_a_slot_held_for_its_reset_is_not_ready_not_rebuilt_and_shown_running(store):
    assert refill.hold_for_refill(store, 1)
    assert refill.hold_for_refill(store, 1) is None

    assert refill.standing(store, 1).state == refill.REFILLING and refill.owed(store) == []
    assert refill.standing(store, 1).shown()["state"] == "running"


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
    store.put(refill.removing(clock, 1))

    first = refill.advance(store, clock, slot)
    assert first.state == refill.DELETING and first.deadline == clock.now + refill.DELETE_RETRY_FIRST
    clock.now += refill.DELETE_RETRY_FIRST - 1
    assert refill.advance(store, clock, slot) == first and len(slot.deletes) == 2
    clock.now += 1
    unanswered = refill.advance(store, clock, slot)
    assert unanswered.state == refill.DELETING and unanswered.reason == "heat timed out"
    assert unanswered.deadline == clock.now + 2 * refill.DELETE_RETRY_FIRST
    clock.now = unanswered.deadline
    again = refill.advance(store, clock, slot)
    assert again.state == refill.DELETING and again.deadline == clock.now + 4 * refill.DELETE_RETRY_FIRST
    assert [one.slot for one in refill.owed(store, clock)] == [1]

    slot.stands = False
    assert refill.advance(store, clock, slot) == refill.Refill(slot=1)


def test_a_delete_heat_is_still_running_is_watched_every_pass_without_asking_again(store):
    clock, slot = Clock(), Deleting(deletes=[[], []])
    store.put(refill.removing(clock, 1))

    watched = refill.advance(store, clock, slot)

    assert watched == refill.removing(clock, 1) and watched.tries == 0
    slot.stands = False
    assert refill.advance(store, clock, slot).state == refill.IDLE


def test_the_wait_between_delete_retries_stops_growing_at_its_ceiling():
    assert [refill.retry_after(tries) for tries in (1, 2, 3)] == [
        refill.DELETE_RETRY_FIRST, 2 * refill.DELETE_RETRY_FIRST, 4 * refill.DELETE_RETRY_FIRST]
    assert refill.retry_after(40) == refill.DELETE_RETRY_MOST


def test_a_start_whose_allocation_was_not_saved_is_undone_to_what_stood_before(store):
    clock = Clock()
    store.put(refill.Refill(slot=1, state=refill.FAILED, wargame="w1", reason="slot 1 was not set up in time"))
    before = refill.standing(store, 1)

    begun = refill.start(store, clock, 1, "w1")
    assert refill.standing(store, 1).state == refill.STARTING

    assert refill.unstart(store, begun) and refill.standing(store, 1) == before
