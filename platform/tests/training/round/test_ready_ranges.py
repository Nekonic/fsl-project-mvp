import contextlib
import copy
import threading
from datetime import UTC, datetime

import pytest

from cr import errors
from sandbox import pool, service, slot_builds
from tests import examples
from tests.shape import refused
from tests.training.round.conftest import build_failed, keep_ready, slot_build_timers_fired
from training.content import checks, wargames
from training.models import Wargame, WargameVersion
from training.round import allocation as allocations
from training.round import deadlines, due

READY_RANGES = "/api/staff/wargames/{}/ready-ranges/"
PLACES = "/api/staff/range/places/"


def state(number: int) -> slot_builds.SlotBuild:
    return slot_builds.standing(service.store(), number)


def states(*numbers: int) -> list[tuple[str, str]]:
    return [(state(number).state, state(number).wargame) for number in numbers]


def counted(client, wargame: str, count: int):
    return client.put(READY_RANGES.format(wargame), {"count": count}, format="json")


def pressed(client, wargame: str):
    return client.post("/api/allocations/", {"wargame": wargame}, format="json")


def test_staff_set_how_many_ranges_a_wargame_keeps_ready_and_one_slot_stays_free_for_a_refill(as_staff, cloud):
    keep_ready({})
    cloud.slots, cloud.missing, cloud.size = 4, {1, 2, 3, 4}, (7, 9216)

    assert counted(as_staff, "w1", 2).status_code == counted(as_staff, "w2", 1).status_code == 200
    raised = states(1, 2, 3, 4)
    over = refused(counted(as_staff, "w2", 2), 400, "ready_ranges_over_slots", "count")
    places = as_staff.get(PLACES).json()
    cloud.missing.clear()
    for number in (1, 2, 3):
        slot_builds.release(service.store(), number)
        cloud.in_slot(number).stood = "w1" if number < 3 else "w2"
    counted(as_staff, "w1", 0)
    slot_build_timers_fired()

    assert raised == [(slot_builds.BUILDING, "w1"), (slot_builds.BUILDING, "w1"), (slot_builds.BUILDING, "w2"),
                      (slot_builds.IDLE, "")]
    assert over["params"] == {"most": 3}
    assert places == {"slots": 4, "in_use": 3, "most_kept_ready": 3, "kept_ready": 3, "vcpus": 21, "ram_mb": 27648}
    assert {one["id"]: one["ready_ranges"] for one in as_staff.get("/api/staff/wargames/").json()} == {"w1": 0, "w2": 1}
    assert [cloud.in_slot(number).stood for number in (1, 2, 3)] == [None, None, "w2"]


def first_check_passed(wargame_id: str) -> None:
    version = WargameVersion.objects.filter(wargame_id=wargame_id).order_by("-number").first()
    version.check_result = {"allocation": 7, "state": checks.RUNNING}
    version.save()
    held = checks.Lines(version.pk, 7)
    held.add("site_answers", True)
    held.finish()
    wargames.forget()


@pytest.mark.parametrize("others, kept", [({"w1": 1}, 1), ({"w1": 1, "w2": 1}, 0)])
def test_a_new_wargame_keeps_a_range_ready_from_its_first_passed_check_if_the_slots_leave_room(as_staff, cloud, others,
                                                                                              kept):
    keep_ready(others)
    cloud.slots, document = 3, copy.deepcopy(examples.exported("w2")["document"])
    made = as_staff.post("/api/staff/wargames/", {"wargame": {"name": "Shop", "lead": "Flask", "about": "A shop."},
                                                  "document": document}, format="json").json()["id"]
    before_it_passed = service.shares(), as_staff.get(PLACES).json()["kept_ready"]

    Wargame.objects.create(pk="w0", name="Closed", ready_ranges=0)
    first_check_passed(made)
    WargameVersion.objects.create(wargame_id="w1", number=9, document=examples.exported("w1")["document"])
    first_check_passed("w1")

    assert before_it_passed == (others, len(others))
    assert service.shares() == {**others, **({made: 1} if kept else {})}
    assert Wargame.objects.get(pk=made).ready_ranges == kept


def test_a_deleted_wargame_leaves_the_slot_its_ready_range_was_being_built_on_free_again(as_staff, cloud):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 3, {2, 3}
    document = copy.deepcopy(examples.exported("w2")["document"])
    made = as_staff.post("/api/staff/wargames/", {"wargame": {"name": "Shop", "lead": "Flask", "about": "A shop."},
                                                  "document": document}, format="json").json()["id"]
    first_check_passed(made)
    raised = states(2)

    assert as_staff.delete(f"/api/staff/wargames/{made}/").status_code == 204
    slot_build_timers_fired()

    assert raised == [(slot_builds.BUILDING, made)]
    assert states(1, 2) == [(slot_builds.IDLE, ""), (slot_builds.IDLE, "")] and cloud.in_slot(2).stood is None


def no_slot_left(cloud, make_user):
    cloud.slots, cloud.missing = 3, {3}
    keep_ready({"w2": 1})
    for name in ("first", "second"):
        allocations.open_allocation(make_user(name), "w1")


def an_empty_slot(cloud, make_user):
    cloud.missing = {1}


def a_failed_build(cloud, make_user):
    cloud.slots, cloud.missing = 3, {3}
    allocations.open_allocation(make_user("first"), "w1")
    build_failed(3, "slot 3's stack was not created and set up in time")


def an_empty_slot_nova_has_no_room_for(cloud, make_user):
    keep_ready({"w2": 1})
    cloud.slots, cloud.missing, cloud.room = 3, {3}, False
    allocations.open_allocation(make_user("first"), "w1")


@pytest.mark.parametrize("standing, taken, deleted", [
    (no_slot_left, 2, 1), (an_empty_slot, 1, 0), (a_failed_build, 3, 0), (an_empty_slot_nova_has_no_room_for, 2, 1)])
def test_a_press_takes_another_wargame_s_idle_ready_range_only_when_no_other_slot_can_take_the_build(
        as_learner, cloud, make_user, monkeypatch, standing, taken, deleted):
    standing(cloud, make_user)
    another_s, deleting = cloud.in_slot(2), type(cloud.in_slot(2)).reset_slot

    def refilled_meanwhile(slot):
        gone = deleting(slot)
        deadlines.fill_soon()
        return gone

    monkeypatch.setattr(type(another_s), "reset_slot", refilled_meanwhile)

    shown = pressed(as_learner, "w1").json()

    assert (shown["slot"], shown["ready"], another_s.resets) == (taken, False, deleted)
    assert states(taken) == [(slot_builds.BUILDING, "w1")] and cloud.in_slot(taken).ensured == ["w1"]
    assert another_s.stood == ("w1" if deleted else "w2")


def a_check(user, number):
    return allocations.open_check(user, "w1", number, lambda wargame: None, checks.CLOSE_GRACE)


def a_try(user, number):
    return allocations.open_try(user, "w1", number, lambda wargame: None)


@pytest.mark.parametrize("opened", [a_check, a_try])
def test_a_staff_check_and_a_try_take_another_wargame_s_idle_ready_range_when_no_number_is_free(
        cloud, make_user, staff, opened):
    no_slot_left(cloud, make_user)
    number = wargames.latest(Wargame.objects.get(pk="w1")).number

    held = opened(staff, number)

    assert (held.slot, cloud.in_slot(2).resets, cloud.in_slot(2).stood) == (2, 1, f"w1.check{number}")
    with pytest.raises(errors.Unavailable) as full:
        opened(staff, number)
    assert full.value.code == "range_quota_full"


def test_a_staff_check_takes_its_own_wargame_s_idle_ready_range_before_another_s():
    looked = service.Seen(numbers=(1, 2, 3), stacks={1: ("w2", pool.READY), 2: ("w10", pool.READY), 3: ("w1", pool.READY)},
                          shares={"w1": 1, "w2": 1, "w10": 1}, room=False, most=3)

    assert service.opening(looked, "w1.check2", set()) == service.Opening(3, build=True, replacing=True)
    assert service.opening(looked, "w1.check2", {3}) == service.Opening(1, build=True, replacing=True)


def test_a_press_leaves_another_wargame_s_ready_range_that_is_still_being_built(as_learner, cloud, make_user):
    keep_ready({"w2": 1})
    cloud.missing = {2}
    allocations.open_allocation(make_user("first"), "w1")
    cloud.missing.clear()
    cloud.in_slot(2).stood, cloud.in_slot(2).stack_state = "w2", "BUILDING"

    refused(pressed(as_learner, "w1"), 503, "range_not_free_yet")
    assert states(2) == [(slot_builds.BUILDING, "w2")] and cloud.in_slot(2).resets == 0


def test_a_wargame_whose_ready_range_was_taken_gets_one_back_on_the_next_slot_left_empty(cloud, make_user, learner):
    first, second = (allocations.open_allocation(user, "w1") for user in (make_user("first"), learner))
    after = []
    for held in (first, second):
        allocations.close_allocation(held)
        slot_build_timers_fired()
        slot_build_timers_fired()
        after.append([cloud.in_slot(number).stood for number in (1, 2)])

    assert (first.slot, second.slot) == (1, 2) and after[0][0] == "w1" and after[1] == ["w1", "w2"]


@pytest.mark.parametrize("stood, handed_out", [
    ({"created": "2026-12-18T15:00:30Z"}, True), ({"created": "2026-12-18T14:59:00Z"}, False),
    ({"nova": "SHUTOFF"}, False), ({"stale": True}, False)],
    ids=["built today in UTC+9", "built yesterday in UTC+9", "shut off", "of an older version"])
def test_a_press_is_handed_a_ready_range_that_can_still_be_used_and_the_pool_is_filled_again_at_once(
        as_learner, cloud, monkeypatch, stood, handed_out):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 3, {2, 3}
    for name, value in stood.items():
        setattr(cloud.in_slot(1), name, value)
    monkeypatch.setattr(service, "clock", lambda: datetime(2026, 12, 19, 14, 0, tzinfo=UTC).timestamp())

    shown = pressed(as_learner, "w1").json()

    assert (shown["slot"] == 1, shown["ready"]) == (handed_out, handed_out)
    assert states(1) == ([(slot_builds.IDLE, "")] if handed_out else [(slot_builds.BUILDING, "w1")])
    assert states(2) == [(slot_builds.BUILDING, "w1")] and cloud.in_slot(1).resets == (0 if handed_out else 1)


@pytest.mark.parametrize("standing, replaced", [
    ({"nova": "SETTING_UP"}, False), ({"nova": "ERROR"}, True), ({"stale": True}, True), ("a failed build", True)],
    ids=str)
def test_the_pool_check_deletes_and_rebuilds_a_kept_range_nobody_could_use(cloud, db, standing, replaced):
    keep_ready({"w1": 1})
    cloud.missing = {2}
    due.arm_from_store()
    if isinstance(standing, str):
        service.store().put(slot_builds.SlotBuild(slot=1, state=slot_builds.FAILED, wargame="w1", reason="timed out"))
    else:
        for name, value in standing.items():
            setattr(cloud.in_slot(1), name, value)

    deadlines.timers.armed.pop(deadlines.POOL_CHECK)[2]()

    assert (cloud.in_slot(1).resets, state(1).state) == (
        (1, slot_builds.BUILDING) if replaced else (0, slot_builds.IDLE))
    assert states(2) == [(slot_builds.IDLE, "")] and deadlines.timers.armed_at(deadlines.POOL_CHECK) is not None


@pytest.mark.django_db(transaction=True)
def test_two_fills_at_once_build_one_range_for_one_place_short(cloud, monkeypatch):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 3, {1, 2, 3}
    both, planning = threading.Barrier(2), cloud.plan_slots

    def read_by_both(numbers=None):
        planned = planning(numbers)
        with contextlib.suppress(threading.BrokenBarrierError):
            both.wait(0.5)
        return planned

    monkeypatch.setattr(cloud, "plan_slots", read_by_both)
    fills = [threading.Thread(target=allocations.fill_pool) for _ in range(2)]
    for one in fills:
        one.start()
    for one in fills:
        one.join(10)

    assert states(1, 2, 3) == [(slot_builds.BUILDING, "w1"), (slot_builds.IDLE, ""), (slot_builds.IDLE, "")]


def test_a_build_the_platform_restarted_in_the_middle_of_is_looked_at_at_once_and_again_soon(cloud, db, monkeypatch):
    keep_ready({"w1": 1})
    cloud.slots, now = 3, service.clock()
    monkeypatch.setattr(deadlines.timers, "now", lambda: now)
    cloud.in_slot(1).stood, cloud.in_slot(2).setup = None, {"waf": "SETTING_UP"}
    for number in (2, 3):
        service.store().put(slot_builds.SlotBuild(slot=number, state=slot_builds.BUILDING, wargame="w1",
                                                  deadline=now + slot_builds.WAIT, stood=True))

    due.arm_from_store()

    assert [state(number).state for number in (2, 3)] == [slot_builds.BUILDING, slot_builds.IDLE]
    assert deadlines.timers.armed_at(deadlines.slot_build_timer(2)) == now + deadlines.READY_RETRY_SECONDS
