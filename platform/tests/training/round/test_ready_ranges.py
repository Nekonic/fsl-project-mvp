import copy
import threading
from datetime import UTC, datetime

from sandbox import service, slot_builds
from tests.shape import refused
from tests.training.content.conftest import example
from tests.training.round.conftest import build_failed, keep_ready, slot_build_timers_fired
from training.content import wargames
from training.models import Wargame, WargameVersion
from training.round import allocation as allocations
from training.round import deadlines
from training.round import due

READY_RANGES = "/api/staff/wargames/{}/ready-ranges/"


def state(number: int) -> slot_builds.SlotBuild:
    return slot_builds.standing(service.store(), number)


def pressed(client, wargame: str) -> dict:
    answered = client.post("/api/allocations/", {"wargame": wargame}, format="json")
    assert answered.status_code in (200, 201), answered.content
    return answered.json()


def test_staff_set_how_many_ranges_a_wargame_keeps_ready_and_a_raise_builds_one_at_once(as_staff, cloud):
    keep_ready({})
    cloud.slots, cloud.missing = 3, {1, 2, 3}

    answered = as_staff.put(READY_RANGES.format("w1"), {"count": 1}, format="json")

    assert answered.status_code == 200, answered.content
    assert Wargame.objects.get(pk="w1").ready_ranges == 1
    assert [(state(number).state, state(number).wargame) for number in (1, 2, 3)] == [
        (slot_builds.BUILDING, "w1"), (slot_builds.IDLE, ""), (slot_builds.IDLE, "")]
    listed = {one["id"]: one["ready_ranges"] for one in as_staff.get("/api/staff/wargames/").json()}
    assert listed == {"w1": 1, "w2": 0}


def test_lowering_the_count_deletes_the_idle_range_no_learner_has_held(as_staff, cloud):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 2, {2}

    as_staff.put(READY_RANGES.format("w1"), {"count": 0}, format="json")
    slot_build_timers_fired()

    assert cloud.in_slot(1).stood is None and state(1).state == slot_builds.IDLE


def test_the_ranges_kept_ready_across_wargames_leave_one_slot_free_for_a_refill(as_staff, cloud):
    keep_ready({})
    cloud.slots = 3

    assert as_staff.put(READY_RANGES.format("w1"), {"count": 2}, format="json").status_code == 200
    over = refused(as_staff.put(READY_RANGES.format("w2"), {"count": 1}, format="json"), 400,
                   "ready_ranges_over_slots", "count")

    assert over["params"] == {"most": 2}
    assert Wargame.objects.get(pk="w2").ready_ranges == 0


def test_a_learner_cannot_set_how_many_ranges_a_wargame_keeps_ready(as_learner, cloud):
    assert as_learner.put(READY_RANGES.format("w1"), {"count": 1}, format="json").status_code == 403


def test_staff_read_the_slots_in_use_and_the_vcpu_and_ram_the_kept_ready_ranges_take(as_staff, cloud):
    keep_ready({"w1": 1, "w2": 1})
    cloud.slots, cloud.missing, cloud.size = 4, {3, 4}, (7, 9216)

    shown = as_staff.get("/api/staff/range/places/").json()

    assert shown == {"slots": 4, "in_use": 2, "most_kept_ready": 3, "kept_ready": 2, "vcpus": 14, "ram_mb": 18432}


def test_a_wargame_with_no_passed_version_keeps_no_range_ready(db, cloud):
    keep_ready({"w1": 1, "w2": 1})
    WargameVersion.objects.filter(wargame_id="w1").update(check_state="unchecked")
    wargames.forget()

    assert service.shares() == {"w2": 1}


def drafted(as_staff) -> str:
    answer = as_staff.post("/api/staff/wargames/", {"wargame": {"name": "Shop", "lead": "Flask", "about": "A shop."},
                                                    "document": copy.deepcopy(example("w2")["document"])},
                           format="json")
    assert answer.status_code == 201, answer.content
    return answer.json()["id"]


def test_a_new_wargame_keeps_one_range_ready_once_it_passes_and_staff_can_set_it_to_none(as_staff, cloud):
    made = drafted(as_staff)
    WargameVersion.objects.filter(wargame_id=made).update(check_state="passed")
    wargames.forget()

    assert Wargame.objects.get(pk=made).ready_ranges == 1 and wargames.ready_counts()[made] == 1
    assert as_staff.put(READY_RANGES.format(made), {"count": 0}, format="json").status_code == 200
    as_staff.post("/api/staff/range/pool/")
    due.arm_from_store()

    assert Wargame.objects.get(pk=made).ready_ranges == 0 and made not in wargames.ready_counts()


def passed_by_its_check(wargame_id: str) -> None:
    from training.content import checks

    version = WargameVersion.objects.filter(wargame_id=wargame_id).order_by("-number").first()
    version.check_result = {"allocation": 7, "state": checks.RUNNING}
    version.save()
    held = checks.Lines(version.pk, 7)
    held.add("site_answers", True)
    held.finish()
    wargames.forget()


def test_a_wargame_whose_first_version_passes_keeps_one_range_ready_while_all_counts_stay_within_the_slots_less_one(
        as_staff, cloud):
    keep_ready({"w1": 1})
    made = drafted(as_staff)
    cloud.slots = 3

    passed_by_its_check(made)

    assert Wargame.objects.get(pk=made).ready_ranges == 1 and wargames.ready_counts() == {"w1": 1, made: 1}


def test_a_wargame_whose_first_version_passes_when_the_counts_fill_the_slots_less_one_keeps_none_ready(as_staff, cloud):
    keep_ready({"w1": 1, "w2": 1})
    made = drafted(as_staff)
    cloud.slots = 3

    passed_by_its_check(made)

    assert Wargame.objects.get(pk=made).ready_ranges == 0, (
        "3r: a new wargame took 1 unchecked, so once the wargames at 1 numbered as many as the slots the pool took "
        "every slot")
    assert wargames.ready_counts() == {"w1": 1, "w2": 1}
    assert sum(wargames.ready_counts().values()) <= as_staff.get("/api/staff/range/places/").json()["most_kept_ready"]


def test_a_wargame_already_keeping_ranges_ready_keeps_its_count_when_a_later_version_passes(as_staff, cloud):
    keep_ready({"w1": 1, "w2": 1})
    cloud.slots = 3
    revised = copy.deepcopy(example("w2")["document"])
    revised["about"] = "A shop, revised."
    WargameVersion.objects.create(wargame_id="w2", number=2, document=revised)

    passed_by_its_check("w2")

    assert Wargame.objects.get(pk="w2").ready_ranges == 1


def test_a_draft_with_no_passed_version_takes_no_place_from_the_wargames_that_keep_ranges_ready(as_staff, cloud):
    keep_ready({})
    made = drafted(as_staff)
    cloud.slots = 3

    assert as_staff.put(READY_RANGES.format("w1"), {"count": 2}, format="json").status_code == 200
    assert Wargame.objects.get(pk=made).ready_ranges == 1
    assert as_staff.get("/api/staff/range/places/").json()["kept_ready"] == 2


def test_the_ready_counts_come_in_wargame_number_order_so_w10_comes_after_w2(db, cloud):
    keep_ready({"w2": 1})
    later = Wargame.objects.create(pk="w10", ready_ranges=1)
    WargameVersion.objects.create(wargame=later, number=1, document={}, check_state="passed")

    assert list(wargames.ready_counts()) == ["w2", "w10"]


def test_a_press_with_no_slot_left_deletes_another_wargame_s_idle_ready_range_and_builds_its_own_there(
        as_learner, cloud, make_user):
    cloud.slots, cloud.missing = 4, {3, 4}
    opened = [allocations.open_allocation(make_user(f"pressed{one}"), "w1") for one in range(3)]
    assert sorted(one.slot for one in opened) == [1, 3, 4] and cloud.in_slot(2).stood == "w2"

    shown = pressed(as_learner, "w1")

    assert shown["slot"] == 2 and shown["ready"] is False
    assert cloud.in_slot(2).resets == 1 and cloud.in_slot(2).ensured == ["w1"] and cloud.in_slot(2).stood == "w1"
    assert (state(2).state, state(2).wargame) == (slot_builds.BUILDING, "w1") and state(2).replaced


def test_the_slot_a_press_frees_by_deleting_another_wargame_s_ready_range_goes_to_the_press_not_to_the_refill(
        as_learner, cloud, make_user, monkeypatch):
    keep_ready({"w2": 1})
    allocations.open_allocation(make_user("first"), "w1")
    taken = cloud.in_slot(2)
    deleting, seen_by_the_refill = taken.reset_slot, []

    def the_refill_runs_once_the_stack_is_gone():
        gone = deleting()
        deadlines.fill_soon()
        seen_by_the_refill.append((taken.stood, state(2).state, state(2).wargame))
        return gone

    monkeypatch.setattr(taken, "reset_slot", the_refill_runs_once_the_stack_is_gone)

    shown = pressed(as_learner, "w1")

    assert seen_by_the_refill == [(None, slot_builds.STARTING, "w1")], (
        "w2 was short of its ready range and slot 2 stood empty while the press deleted it")
    assert shown["slot"] == 2 and taken.ensured == ["w1"]
    assert (state(2).state, state(2).wargame) == (slot_builds.BUILDING, "w1")


def test_the_wargame_whose_ready_range_a_press_deleted_gets_it_back_on_the_next_slot_left_empty(
        cloud, make_user, learner):
    first = allocations.open_allocation(make_user("first"), "w1")
    second = allocations.open_allocation(learner, "w1")
    assert (first.slot, second.slot) == (1, 2)

    allocations.close_allocation(first)
    slot_build_timers_fired()
    assert (cloud.in_slot(1).stood, state(1).state) == ("w1", slot_builds.IDLE), (
        "w1, the closing range's wargame, is short of its ready range too and keeps its own slot")
    allocations.close_allocation(second)
    slot_build_timers_fired()
    slot_build_timers_fired()

    assert (cloud.in_slot(2).stood, state(2).state) == ("w2", slot_builds.IDLE)


def test_a_press_builds_on_an_empty_slot_before_it_deletes_another_wargame_s_ready_range(as_learner, cloud):
    cloud.missing = {1}

    shown = pressed(as_learner, "w1")

    assert shown["slot"] == 1 and cloud.in_slot(2).resets == 0 and cloud.in_slot(2).stood == "w2"


def test_a_press_builds_over_a_failed_build_before_it_deletes_another_wargame_s_ready_range(
        as_learner, cloud, make_user):
    cloud.slots, cloud.missing = 3, {3}
    allocations.open_allocation(make_user("first"), "w1")
    assert state(3).state == slot_builds.BUILDING
    build_failed(3, "slot 3's stack was not created and set up in time")

    shown = pressed(as_learner, "w1")

    assert shown["slot"] == 3 and cloud.in_slot(2).resets == 0 and cloud.in_slot(2).stood == "w2"


def test_a_press_does_not_take_another_wargame_s_ready_range_while_it_is_still_built(as_learner, cloud, make_user):
    keep_ready({"w2": 1})
    cloud.missing = {2}
    allocations.open_allocation(make_user("first"), "w1")
    assert (state(2).state, state(2).wargame) == (slot_builds.BUILDING, "w2")
    cloud.missing.clear()
    cloud.in_slot(2).stood, cloud.in_slot(2).stack_state = "w2", "BUILDING"

    refused(as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json"), 503, "range_quota_full")
    assert (state(2).state, state(2).wargame) == (slot_builds.BUILDING, "w2") and cloud.in_slot(2).resets == 0


def test_with_no_room_in_nova_a_press_still_takes_another_wargame_s_ready_range(as_learner, cloud, make_user):
    keep_ready({"w2": 1})
    cloud.slots, cloud.missing, cloud.room = 3, {3}, False
    assert allocations.open_allocation(make_user("first"), "w1").slot == 1

    shown = pressed(as_learner, "w1")

    assert shown["slot"] == 2 and cloud.in_slot(2).resets == 1 and cloud.in_slot(2).ensured == ["w1"], (
        "slot 3 stands empty, but Nova has no room for 4 more VMs; deleting w2's stack makes the room")


def test_taking_a_ready_range_starts_its_refill_at_once(as_learner, cloud):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 3, {2, 3}

    shown = pressed(as_learner, "w1")

    assert shown["slot"] == 1 and state(1).state == slot_builds.IDLE
    assert [(state(number).state, state(number).wargame) for number in (2, 3)] == [
        (slot_builds.BUILDING, "w1"), (slot_builds.IDLE, "")]


def test_a_ready_range_nova_shut_off_is_not_handed_out_and_is_deleted_and_built_again(as_learner, cloud):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 3, {2, 3}
    cloud.in_slot(1).nova = "SHUTOFF"

    shown = pressed(as_learner, "w1")

    assert shown["slot"] != 1
    assert cloud.in_slot(1).resets == 1 and state(1).state == slot_builds.BUILDING and state(1).replaced


def test_a_pool_range_whose_box_did_not_answer_ssh_stays_ready_through_a_fill(as_staff, cloud):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 2, {2}
    cloud.in_slot(1).nova = "SETTING_UP"

    as_staff.post("/api/staff/range/pool/")

    assert state(1).state == slot_builds.IDLE and cloud.in_slot(1).resets == 0


def test_a_fill_deletes_a_pool_range_nova_reports_in_error_before_it_builds_it_again(as_staff, cloud):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 2, {2}
    cloud.in_slot(1).nova = "ERROR"

    as_staff.post("/api/staff/range/pool/")

    assert cloud.in_slot(1).resets == 1 and state(1).state == slot_builds.BUILDING and state(1).replaced
    assert state(2).state == slot_builds.IDLE


def test_a_fill_deletes_the_stack_a_failed_build_left_before_it_builds_again(as_staff, cloud):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 2, {2}
    service.store().put(slot_builds.SlotBuild(slot=1, state=slot_builds.FAILED, wargame="w1", reason="timed out"))

    as_staff.post("/api/staff/range/pool/")

    assert cloud.in_slot(1).resets == 1 and state(1).state == slot_builds.BUILDING and state(1).replaced


def test_a_pool_range_built_on_an_earlier_day_in_utc9_is_not_handed_out_and_is_replaced(
        as_learner, cloud, monkeypatch):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 3, {2, 3}
    cloud.in_slot(1).created = "2026-12-18T14:59:00Z"
    monkeypatch.setattr(service, "clock", lambda: datetime(2026, 12, 18, 15, 1, tzinfo=UTC).timestamp())

    shown = pressed(as_learner, "w1")

    assert shown["slot"] != 1, "the range was built at 23:59 UTC+9 and its posts are dated the day before"
    assert cloud.in_slot(1).resets == 1


def test_a_pool_range_built_earlier_the_same_day_in_utc9_is_handed_out(as_learner, cloud, monkeypatch):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 3, {2, 3}
    cloud.in_slot(1).created = "2026-12-18T15:00:30Z"
    monkeypatch.setattr(service, "clock", lambda: datetime(2026, 12, 19, 14, 0, tzinfo=UTC).timestamp())

    assert pressed(as_learner, "w1")["slot"] == 1


def test_a_fill_asked_while_another_runs_waits_for_it(cloud, monkeypatch):
    entered, release, order = threading.Event(), threading.Event(), []

    def slow(held, unheld):
        order.append("start")
        entered.set()
        release.wait(5)
        order.append("end")

    monkeypatch.setattr(service, "fill_pool", slow)
    monkeypatch.setattr(allocations, "held_slots", set)
    monkeypatch.setattr(allocations, "slots", list)
    monkeypatch.setattr(deadlines, "follow_slot_builds", lambda: None)
    first = threading.Thread(target=allocations.fill_pool)
    first.start()
    assert entered.wait(5)
    entered.clear()
    second = threading.Thread(target=allocations.fill_pool)
    second.start()

    assert not entered.wait(0.3), "two fills counted the same snapshot and each built a refill"
    release.set()
    first.join(5)
    second.join(5)
    assert order == ["start", "end", "start", "end"]


def test_startup_fills_the_pool_and_arms_a_check_that_replaces_a_stale_range(db, cloud):
    keep_ready({"w1": 1})
    cloud.slots, cloud.missing = 2, {1, 2}

    due.arm_from_store()

    assert [state(number).wargame for number in (1, 2)].count("w1") == 1
    assert deadlines.timers.armed_at(deadlines.POOL_CHECK) is not None
    cloud.missing.clear()
    slot_build_timers_fired()
    built = next(number for number in (1, 2) if cloud.in_slot(number).stood == "w1")
    cloud.in_slot(built).stale = True
    deadlines.timers.armed[deadlines.POOL_CHECK][2]()
    assert cloud.in_slot(built).resets == 1 and state(built).state == slot_builds.BUILDING


def test_a_passed_check_fills_the_pool_so_a_range_of_the_older_version_is_replaced(db, cloud, monkeypatch):
    asked = []
    monkeypatch.setattr(allocations, "refill_soon", lambda: asked.append(True))
    from training.content import checks

    version = WargameVersion.objects.get(wargame_id="w1")
    version.check_result = {"allocation": 7, "state": checks.RUNNING}
    version.save()
    held = checks.Lines(version.pk, 7)
    held.add("site_answers", True)
    held.finish()

    assert asked == [True]


def test_a_build_the_platform_restarted_in_the_middle_of_is_looked_at_again_soon_not_at_its_deadline(
        db, cloud, monkeypatch):
    keep_ready({})
    now = service.clock()
    monkeypatch.setattr(deadlines.timers, "now", lambda: now)
    cloud.in_slot(2).setup = {"waf": "SETTING_UP"}
    service.store().put(slot_builds.SlotBuild(slot=2, state=slot_builds.BUILDING, wargame="w1",
                                              deadline=now + slot_builds.WAIT, stood=True))

    due.arm_from_store()

    assert state(2).state == slot_builds.BUILDING
    assert deadlines.timers.armed_at(deadlines.slot_build_timer(2)) == now + deadlines.READY_RETRY_SECONDS, (
        "the ready notices sent while the platform was down are lost, so the build waited for its deadline")
