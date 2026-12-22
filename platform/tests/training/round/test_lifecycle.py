import dataclasses
import ipaddress
import json
import threading
from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from cr import errors
from sandbox import slot_builds
from sandbox import service as sandbox
from sandbox.runner import RangeUnavailable
from telemetry import command_log
from telemetry import events as log
from testing import factories, fakerange
from testing.fakes import JUDGE_CHECK, check_runner
from tests import examples
from tests.shape import refused
from tests.training.round.conftest import build_failed, driven, published, pvp, slot_build_timers_fired, url, keep_ready
from training.content import problems as content
from training.content import trials
from training.content import wargames as stored_wargames
from training.defence import rules, ruletest
from training.attack import origins
from training.models import Allocation, Origin, Player, Round
from training.round import allocation as allocations
from training.round import lifecycle as service
from training.round import deadlines, due, player_tokens


CRS_SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"
RU_US_BR = (fakerange.RU, fakerange.US, fakerange.BR)


def kinds(found):
    return [event["kind"] for event in log.after(found.pk, 0, log.Viewer(staff=True)).events]


def test_opening_an_allocation_takes_a_free_slot_that_serves_the_wargame(as_learner, cloud, learner):
    answer = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    assert answer.status_code == 201, answer.content
    shown = answer.json()
    assert shown["slot"] == 1 and shown["ready"] is True and shown["wargame"] == "w1"
    assert Allocation.objects.get(pk=shown["allocation"]).opened_by == learner


def test_opening_the_same_wargame_again_gives_back_the_range_the_learner_already_holds(as_learner, cloud, learner):
    first = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")
    again = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    assert first.status_code == 201 and again.status_code == 200, again.content
    assert again.json()["allocation"] == first.json()["allocation"]
    assert Allocation.objects.filter(opened_by=learner, closed=None).count() == 1


def test_an_open_that_lands_while_another_is_choosing_a_slot_gives_back_that_one(as_learner, cloud, learner, monkeypatch):
    from sandbox import substrate

    whole_range = substrate.whole_range
    landed = []

    def meanwhile(*given):
        if not landed:
            monkeypatch.setattr(substrate, "whole_range", whole_range)
            landed.append(allocations.open_allocation(learner, "w1"))
        return whole_range(*given)

    monkeypatch.setattr(substrate, "whole_range", meanwhile)
    answer = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    assert answer.status_code == 200, answer.content
    assert answer.json()["allocation"] == landed[0].pk
    assert Allocation.objects.filter(opened_by=learner, closed=None).count() == 1


def test_a_learner_holding_a_range_with_no_round_is_refused_another_wargame(as_learner, cloud, learner):
    held = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json").json()

    answer = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json")

    assert refused(answer, 409, "range_held")["params"] == {"allocation": held["allocation"], "wargame": "w1"}
    assert Allocation.objects.filter(opened_by=learner, closed=None).count() == 1


def test_a_learner_whose_range_has_a_round_under_way_opens_no_second_range(as_learner, cloud, learner, make_user):
    playing = allocations.open_allocation(learner, "w1")
    service.create_round(playing, None, "pvp", {"attack": {"username": learner.username},
                                                "defence": {"username": make_user("other").username}})

    other_wargame = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json")
    same_wargame = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    assert refused(other_wargame, 409, "range_held")["params"] == {"allocation": playing.pk, "wargame": "w1"}
    assert same_wargame.status_code == 200 and same_wargame.json()["allocation"] == playing.pk
    assert Allocation.objects.filter(opened_by=learner, closed=None).count() == 1


def test_staff_may_hold_several_ranges_with_no_round(as_staff, cloud):
    first = as_staff.post("/api/allocations/", {"wargame": "w2"}, format="json")
    again = as_staff.post("/api/allocations/", {"wargame": "w1"}, format="json")

    assert first.status_code == 201 and again.status_code == 201, again.content


def test_my_held_allocations_list_every_open_range_i_hold_with_its_rounds_so_a_refusal_points_somewhere(
        as_learner, cloud, learner, make_user):
    held = allocations.open_allocation(learner, "w1")
    playing = allocations.open_allocation(learner, "w2")
    other = make_user("other")
    made = service.create_round(playing, None, "pvp", {"attack": {"username": other.username},
                                                       "defence": {"open": True}})

    listed = as_learner.get("/api/allocations/")
    as_learner.force_authenticate(other)

    assert listed.status_code == 200, listed.content
    assert [(line["allocation"], line["wargame"], [one["round"] for one in line["rounds"]])
            for line in listed.json()] == [(held.pk, "w1", []), (playing.pk, "w2", [made.round.pk])], (
        "review r31 A1: home said 열어 둔 range 957부터 반납하세요 while the list left out the range with a running round")
    assert as_learner.get("/api/allocations/").json() == []


def test_my_held_allocations_say_how_many_of_their_rounds_have_ended(as_learner, cloud, learner, make_user):
    empty = allocations.open_allocation(learner, "w1")
    played = allocations.open_allocation(learner, "w2")
    made = service.create_round(played, None, "pvp", {"attack": {"username": learner.username},
                                                     "defence": {"username": make_user("other").username}})
    Round.objects.filter(pk=made.round.pk).update(phase="ended", ended=timezone.now())

    listed = {line["allocation"]: line for line in as_learner.get("/api/allocations/").json()}

    assert listed[empty.pk]["ended_rounds"] == 0
    assert listed[played.pk]["ended_rounds"] == 1, (
        "review r29 A5: home named a range whose round had ended 라운드 없이 열어 둔 range")


def test_a_press_with_every_range_taken_answers_range_quota_full_at_once(as_learner, cloud, make_user):
    allocations.open_allocation(make_user("first"), "w1")
    assert allocations.open_allocation(make_user("second"), "w2").slot == 2

    refused(as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json"), 503, "range_quota_full")
    assert Allocation.objects.count() == 2 and cloud.in_slot(1).resets == cloud.in_slot(2).resets == 0


@pytest.fixture
def on_demand(cloud):
    keep_ready({})
    cloud.standing_from_the_start = False
    return cloud


def test_with_no_ready_range_a_press_builds_one_on_the_lowest_free_number_and_opens_it_not_ready(
        as_learner, on_demand, learner):
    answer = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json")

    assert answer.status_code == 201, answer.content
    shown = answer.json()
    assert shown["slot"] == 1 and shown["ready"] is False and shown["closed_reason"] == ""
    assert on_demand.in_slot(1).ensured == ["w2"], "the build starts inside the press, not on the slot's build timer"
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.BUILDING
    expires = datetime.fromisoformat(shown["expires_at"].replace("Z", "+00:00"))
    assert expires < timezone.now() + timedelta(minutes=6), "a range nobody waits for is given up within minutes"
    slot_build_timers_fired()
    slot_build_timers_fired()
    read = as_learner.get(f"/api/allocations/{shown['allocation']}/").json()
    assert read["ready"] is True and on_demand.in_slot(1).configured == 1
    beat = as_learner.post(f"/api/allocations/{shown['allocation']}/heartbeat/").json()["expires_at"]
    assert datetime.fromisoformat(beat.replace("Z", "+00:00")) > timezone.now() + timedelta(minutes=20)


def test_with_no_room_in_the_quota_a_press_is_refused_at_once_and_opens_nothing(as_learner, on_demand):
    on_demand.room = False

    refused(as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json"), 503, "range_quota_full")
    assert not Allocation.objects.exists() and on_demand.in_slot(1).ensured == []


def test_with_no_room_in_the_quota_a_press_is_refused_at_once_on_a_number_whose_failed_build_left_no_stack(
        as_learner, on_demand):
    build_failed(1, "slot 1's stack was not created and set up in time")
    on_demand.room = False
    assert on_demand.standing_stacks() == {}

    refused(as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json"), 503, "range_quota_full")
    assert not Allocation.objects.exists() and on_demand.in_slot(1).ensured == []


def test_a_press_beyond_max_ranges_answers_range_quota_full_while_nova_s_limits_still_have_room(
        as_learner, on_demand, make_user):
    on_demand.slots, on_demand.room = 4, True
    for one in range(4):
        allocations.open_allocation(make_user(f"pressed{one}"), "w1" if one % 2 else "w2")

    refused(as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json"), 503, "range_quota_full")
    assert sorted(Allocation.objects.values_list("slot", flat=True)) == [1, 2, 3, 4]
    assert on_demand.in_slot(5).ensured == [], (
        "P6 acceptance: Nova's limits held five ranges but com01 placed four, and the fifth failed No valid host")


def test_a_stack_standing_above_a_lowered_max_ranges_counts_toward_it(as_learner, on_demand, make_user):
    on_demand.slots = 5
    opened = [allocations.open_allocation(make_user(f"held{one}"), "w2") for one in range(5)]
    allocations.close_allocation(opened[3])
    slot_build_timers_fired()
    on_demand.slots = 4
    assert sorted(on_demand.standing_stacks()) == [1, 2, 3, 5]

    refused(as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json"), 503, "range_quota_full")
    assert on_demand.in_slot(4).ensured == ["w2"], "four stacks already stand, one of them on slot 5 above the cap"


def test_filling_the_pool_builds_no_range_past_a_lowered_max_ranges(on_demand, make_user):
    on_demand.slots = 5
    opened = [allocations.open_allocation(make_user(f"held{one}"), "w2") for one in range(5)]
    allocations.close_allocation(opened[3])
    slot_build_timers_fired()
    on_demand.slots = 4
    keep_ready({"w1": 1})

    allocations.fill_pool()

    assert on_demand.in_slot(4).ensured == ["w2"] and slot_builds.standing(sandbox.store(), 4).state == slot_builds.IDLE


def test_a_number_whose_stack_is_still_deleting_is_not_taken_again(as_learner, on_demand, make_user):
    first = allocations.open_allocation(make_user("first"), "w1")
    on_demand.in_slot(1).deletes_at_once = False
    allocations.close_allocation(first)

    second = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json").json()

    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.DELETING
    assert second["slot"] == 2
    slot_build_timers_fired()
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.DELETING
    on_demand.in_slot(1).stood = None
    slot_build_timers_fired()
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE
    assert allocations.open_allocation(make_user("third"), "w2").slot == 1


def test_closing_a_range_whose_wargame_keeps_no_ready_range_deletes_it_without_a_rebuild(cloud, make_user):
    keep_ready({})
    held = allocations.open_allocation(make_user("first"), "w1")

    allocations.close_allocation(held)
    slot_build_timers_fired()

    assert held.slot == 1 and cloud.in_slot(1).stood is None
    assert cloud.in_slot(1).ensured == [] and slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE
    assert Allocation.objects.get(pk=held.pk).closed_reason == "ended_by_operator"


def test_leaving_a_range_while_it_builds_deletes_its_stack(on_demand, make_user):
    held = allocations.open_allocation(make_user("first"), "w1")
    assert on_demand.in_slot(1).stood == "w1"

    allocations.close_allocation(held)
    slot_build_timers_fired()

    assert on_demand.in_slot(1).stood is None and on_demand.in_slot(1).configured == 0
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE


def test_a_stale_second_close_of_a_left_range_leaves_the_next_press_s_build_on_that_number(on_demand, make_user):
    first = allocations.open_allocation(make_user("first"), "w1")
    stale = Allocation.objects.get(pk=first.pk)
    allocations.close_allocation(first)
    slot_build_timers_fired()
    second = allocations.open_allocation(make_user("second"), "w1")
    assert second.slot == first.slot and slot_builds.standing(sandbox.store(), first.slot).state == slot_builds.BUILDING

    allocations.close_allocation(stale)

    building = slot_builds.standing(sandbox.store(), first.slot)
    assert building.state == slot_builds.BUILDING and building.state in slot_builds.OWED and building.wargame == "w1"


def test_a_press_while_a_building_range_is_left_does_not_take_the_number_whose_stack_is_being_deleted(
        on_demand, make_user, monkeypatch):
    first = allocations.open_allocation(make_user("first"), "w1")
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.BUILDING
    deleting = type(on_demand.in_slot(1)).reset_slot
    pressed = []

    def pressed_meanwhile(slot):
        pressed.append(allocations.open_allocation(make_user("second"), "w1"))
        return deleting(slot)

    monkeypatch.setattr(type(on_demand.in_slot(1)), "reset_slot", pressed_meanwhile)
    allocations.close_allocation(first)
    monkeypatch.setattr(type(on_demand.in_slot(1)), "reset_slot", deleting)
    slot_build_timers_fired()
    slot_build_timers_fired()
    [second] = pressed
    second.refresh_from_db()

    assert second.slot == 2 and second.closed is None, (
        "review r190: the press took slot 1 while its build was being left, and then read ready with no stack")
    assert on_demand.in_slot(1).stood is None and slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE
    assert allocations.ready(second) and on_demand.in_slot(2).stood == "w1"


def test_a_press_while_the_pool_is_filled_keeps_the_build_it_started_on_a_failed_number(
        on_demand, make_user, monkeypatch):
    on_demand.slots = 1
    on_demand.room = True
    build_failed(1, "slot 1's stack was not created and set up in time")
    reading_plans = type(on_demand).plan_slots
    pressed = []

    def pressed_meanwhile(self, numbers=None):
        if not pressed:
            pressed.append(allocations.open_allocation(make_user("second"), "w1"))
        return reading_plans(self, numbers)

    monkeypatch.setattr(type(on_demand), "plan_slots", pressed_meanwhile)
    allocations.fill_pool()
    monkeypatch.setattr(type(on_demand), "plan_slots", reading_plans)
    after_filling = slot_builds.standing(sandbox.store(), 1).state
    slot_build_timers_fired()
    slot_build_timers_fired()
    [second] = pressed
    second.refresh_from_db()

    assert after_filling != slot_builds.DELETING, (
        "review r190: filling the pool wrote deleting over the build the press had started on slot 1")
    assert second.closed is None and allocations.ready(second) and on_demand.in_slot(1).stood == "w1"


def left_by_a_closer_that_died(make_user, monkeypatch, run_out: bool = True, stalled: list | None = None) -> Allocation:
    held = allocations.open_allocation(make_user("first"), "w1")
    slot_build_timers_fired()
    slot_build_timers_fired()
    assert held.slot == 1 and allocations.ready(held)
    finishing = allocations.finish_closing
    monkeypatch.setattr(allocations, "finish_closing", lambda *given: (stalled if stalled is not None else []).append(given))
    allocations.close_allocation(held)
    monkeypatch.setattr(allocations, "finish_closing", finishing)
    kept = sandbox.store()
    assert slot_builds.standing(kept, 1).state == slot_builds.REFILLING
    if run_out:
        kept.put(dataclasses.replace(slot_builds.standing(kept, 1), deadline=0.0))
    return held


def test_a_close_whose_closer_died_after_its_hold_is_finished_by_filling_the_pool_once_the_hold_runs_out(
        on_demand, make_user, monkeypatch):
    left_by_a_closer_that_died(make_user, monkeypatch)

    allocations.fill_pool()
    slot_build_timers_fired()
    second = allocations.open_allocation(make_user("second"), "w1")

    assert on_demand.in_slot(1).resets == 1, (
        "third review r190: a platform restart between the hold and the return left slot 1 refilling for good")
    assert second.slot == 1 and on_demand.in_slot(1).ensured == ["w1", "w1", "w1"]


def test_a_slow_closer_that_finishes_after_its_close_was_taken_over_leaves_the_next_press_s_stack_standing(
        on_demand, make_user, monkeypatch):
    stalled = []
    left_by_a_closer_that_died(make_user, monkeypatch, stalled=stalled)
    allocations.fill_pool()
    slot_build_timers_fired()
    second = allocations.open_allocation(make_user("second"), "w1")
    slot_build_timers_fired()
    slot_build_timers_fired()
    assert second.slot == 1 and allocations.ready(second) and on_demand.in_slot(1).resets == 1

    [(held, closed, holding, rebuild)] = stalled
    allocations.finish_closing(held, closed, holding, rebuild)

    assert on_demand.in_slot(1).resets == 1 and on_demand.in_slot(1).stood == "w1", (
        "r190: a closer whose last reads ran past its hold returned slot 1 again and deleted the next press's stack")
    assert allocations.ready(second) and slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE


def test_a_close_whose_closer_died_is_finished_at_its_hold_deadline_and_rebuilt_for_a_short_pool_count(
        on_demand, make_user, monkeypatch):
    left_by_a_closer_that_died(make_user, monkeypatch)
    keep_ready({"w1": 1})
    deadlines.timers.clear()

    due.arm_from_store()
    deadlines.timers.run_due()
    assert on_demand.in_slot(1).resets == 1 and slot_builds.standing(sandbox.store(), 1).state == slot_builds.BUILDING
    slot_build_timers_fired()
    slot_build_timers_fired()

    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE and on_demand.in_slot(1).stood == "w1"
    assert on_demand.in_slot(1).ensured == ["w1", "w1", "w1"]


def test_a_close_still_within_its_hold_is_left_to_its_closer(on_demand, make_user, monkeypatch):
    left_by_a_closer_that_died(make_user, monkeypatch, run_out=False)

    allocations.fill_pool()
    due.arm_from_store()
    deadlines.timers.run_due()

    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.REFILLING
    assert deadlines.timers.armed_at(deadlines.close_hold(1)) == slot_builds.standing(sandbox.store(), 1).deadline
    assert on_demand.in_slot(1).resets == 0 and on_demand.in_slot(1).stood == "w1"


def test_a_press_build_that_fails_after_its_allocation_was_left_keeps_the_delete_the_close_wrote(
        on_demand, make_user, monkeypatch):
    slot = on_demand.in_slot(1)
    real = type(slot).ensure_slot

    def created_then_read_failed(self, renew=True, wargame=""):
        real(self, renew, wargame)
        allocations.close_allocation(Allocation.objects.get(slot=1, closed=None))
        self.stood = "w1"
        raise RangeUnavailable("the read after the create timed out")

    slot.deletes_at_once = False
    monkeypatch.setattr(type(slot), "ensure_slot", created_then_read_failed)
    with pytest.raises(errors.Unavailable):
        allocations.open_allocation(make_user("first"), "w1")
    monkeypatch.setattr(type(slot), "ensure_slot", real)

    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.DELETING, (
        "third review r190: the failed press wrote failed over the close's delete, and the stack stood with nothing owed")
    slot.deletes_at_once = True
    slot_build_timers_fired()
    assert slot.stood is None and slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE


def test_a_press_in_another_process_while_a_range_is_left_never_reads_ready_with_no_stack(
        cloud, make_user, monkeypatch):
    keep_ready({})
    cloud.in_slot(2).stood = None
    first = allocations.open_allocation(make_user("first"), "w1")
    assert first.slot == 1 and allocations.ready(first)
    holding = sandbox.hold_for_close
    own_choosing = allocations.choosing
    pressed = []

    def pressed_in_another_process(slot):
        if not pressed:
            monkeypatch.setattr(allocations, "choosing", threading.Lock())
            pressed.append(allocations.open_allocation(make_user("second"), "w1"))
            monkeypatch.setattr(allocations, "choosing", own_choosing)
        return holding(slot)

    monkeypatch.setattr(sandbox, "hold_for_close", pressed_in_another_process)
    allocations.close_allocation(first)
    monkeypatch.setattr(sandbox, "hold_for_close", holding)
    slot_build_timers_fired()
    [second] = pressed
    second.refresh_from_db()

    assert second.slot != 1, "review r190: the press took slot 1 between its close and its hold"
    assert not (allocations.ready(second) and cloud.in_slot(second.slot).stood is None)


def test_a_range_that_did_not_build_closes_its_allocation_with_the_reason_and_deletes_its_stack(
        as_learner, on_demand, learner):
    opened = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json").json()
    build_failed(1, "slot 1's stack was not created and set up in time")

    read = as_learner.get(f"/api/allocations/{opened['allocation']}/").json()

    assert read["closed"] is not None and read["closed_reason"] == "range_build_failed"
    assert on_demand.in_slot(1).stood is None


def test_the_failed_build_sweep_closes_an_allocation_whose_range_did_not_build(on_demand, make_user):
    held = allocations.open_allocation(make_user("first"), "w1")
    build_failed(1, "slot 1's stack was not created and set up in time")

    assert allocations.close_failed_builds() == [held.pk]
    assert Allocation.objects.get(pk=held.pk).closed_reason == "range_build_failed"


def test_a_build_the_cloud_refuses_at_the_press_is_answered_at_once_and_leaves_no_allocation_open(
        as_learner, on_demand):
    on_demand.in_slot(1).fails_to_build = "no active image cr-kali-bake1 in Glance"

    refused(as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json"), 503, "range_drifted")

    [held] = Allocation.objects.all()
    assert held.closed is not None and held.closed_reason == "range_build_failed"


def a_range_left_ready_on_slot_1(on_demand, make_user) -> Allocation:
    held = allocations.open_allocation(make_user("first"), "w1")
    slot_build_timers_fired()
    slot_build_timers_fired()
    assert held.slot == 1 and allocations.ready(held)
    return held


def unreachable(*given, **named):
    raise RangeUnavailable("could not reach heat: read timed out")


def seconds_later(monkeypatch, seconds: float) -> None:
    later = sandbox.clock() + seconds
    monkeypatch.setattr(sandbox, "clock", lambda: later)


def test_a_delete_heat_did_not_answer_stays_owed_and_is_asked_again_after_its_retry_time(
        on_demand, make_user, monkeypatch):
    held = a_range_left_ready_on_slot_1(on_demand, make_user)
    slot = on_demand.in_slot(1)
    resetting, deleting = type(slot).reset_slot, type(slot).teardown_slot
    monkeypatch.setattr(type(slot), "reset_slot", lambda self: [])
    allocations.close_allocation(held)
    monkeypatch.setattr(type(slot), "reset_slot", resetting)
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.DELETING and slot.stood == "w1"

    monkeypatch.setattr(type(slot), "teardown_slot", unreachable)
    slot_build_timers_fired()
    monkeypatch.setattr(type(slot), "teardown_slot", deleting)
    owed = slot_builds.standing(sandbox.store(), 1)
    assert owed.state == slot_builds.DELETING and "timed out" in owed.reason, (
        "fourth review r190: one unanswered stack listing while deleting wrote failed, and nothing owed the delete")
    deadlines.advance_slot_build(1)
    assert slot.stood == "w1", "the delete is asked again only once its retry time has passed"
    assert deadlines.timers.armed_at(deadlines.slot_build_timer(1)) is not None

    seconds_later(monkeypatch, slot_builds.DELETE_RETRY_FIRST + 1)
    deadlines.advance_slot_build(1)

    assert slot.stood is None and slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE


def test_a_return_whose_delete_call_failed_leaves_the_delete_owed_to_the_slot_s_build_timer(
        on_demand, make_user, monkeypatch):
    held = a_range_left_ready_on_slot_1(on_demand, make_user)
    slot = on_demand.in_slot(1)
    resetting = type(slot).reset_slot
    monkeypatch.setattr(type(slot), "reset_slot", unreachable)
    allocations.close_allocation(held)
    monkeypatch.setattr(type(slot), "reset_slot", resetting)
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.DELETING, (
        "fourth review r190: a return whose delete call failed wrote failed and left the stack standing for good")
    assert deadlines.timers.armed_at(deadlines.slot_build_timer(1)) is not None

    deadlines.advance_slot_build(1)

    assert slot.stood is None and slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE


def test_a_press_on_a_number_whose_build_failed_deletes_the_stack_left_there_and_builds_a_fresh_one(
        cloud, make_user):
    keep_ready({})
    build_failed(1, "slot 1 was not set up in time: ssh refused")
    assert cloud.in_slot(1).stood == "w1"

    held = allocations.open_allocation(make_user("second"), "w1")
    slot_build_timers_fired()
    slot_build_timers_fired()

    assert held.slot == 1 and cloud.in_slot(1).resets == 1, (
        "fourth review r190: the press was handed the stack a previous learner had used on slot 1")
    assert allocations.ready(held) and cloud.in_slot(1).stood == "w1"


def test_a_press_that_loses_the_ready_range_to_another_press_builds_on_the_free_number(
        as_learner, cloud, make_user, monkeypatch):
    keep_ready({"w1": 1})
    cloud.in_slot(2).stood = None
    seeing = sandbox.seen
    landed = []

    def another_press_meanwhile(*given):
        looked = seeing(*given)
        if not landed:
            landed.append(None)
            landed[0] = allocations.open_allocation(make_user("first"), "w1")
        return looked

    monkeypatch.setattr(sandbox, "seen", another_press_meanwhile)
    answer = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    assert landed[0].slot == 1 and cloud.has_room()
    assert answer.status_code == 201, answer.content
    assert answer.json()["slot"] == 2 and slot_builds.standing(sandbox.store(), 2).wargame == "w1", (
        "the first press's refill builds w1 on the free number and the second press takes that build")


def test_a_press_that_keeps_losing_its_choice_reads_the_cloud_again_at_most_twice_and_asks_to_retry(
        as_learner, cloud, make_user, monkeypatch):
    keep_ready({})
    cloud.in_slot(2).stood = None
    allocations.open_allocation(make_user("first"), "w1")
    keep_ready({"w1": 1})
    reads = []

    def read_before_the_first_press_took_slot_1(whole, wargame, held):
        reads.append(sorted(held))
        return sandbox.Seen(numbers=(1, 2), stacks={1: ("w1", "READY")}, shares={"w1": 1}, most=2)

    monkeypatch.setattr(sandbox, "seen", read_before_the_first_press_took_slot_1)

    refused(as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json"), 503, "range_unavailable")
    assert len(reads) == 1 + sandbox.ROOM_REREADS and cloud.in_slot(2).ensured == []
    assert Allocation.objects.count() == 1


def test_a_press_reads_the_cloud_before_it_takes_the_press_lock(on_demand, make_user, monkeypatch):
    seen = []
    reading_stacks, reading_room = type(on_demand).standing_stacks, type(on_demand).has_room

    def stacks(self):
        seen.append(("standing_stacks", allocations.choosing.within.locked()))
        return reading_stacks(self)

    def room(self):
        seen.append(("has_room", allocations.choosing.within.locked()))
        return reading_room(self)

    monkeypatch.setattr(type(on_demand), "standing_stacks", stacks)
    monkeypatch.setattr(type(on_demand), "has_room", room)
    allocations.open_allocation(make_user("first"), "w1")

    assert {name for name, _ in seen} == {"standing_stacks", "has_room"}
    assert not any(locked for _, locked in seen), (
        "fourth review r190: a slow Heat or Nova read held the lock every close and the refill service wait on")


def test_a_press_whose_allocation_is_not_saved_leaves_no_build_behind(on_demand, make_user, monkeypatch):
    def lost(**given):
        raise RuntimeError("server closed the connection unexpectedly")

    creating = Allocation.objects.create
    monkeypatch.setattr(Allocation.objects, "create", lost)
    with pytest.raises(RuntimeError):
        allocations.open_allocation(make_user("first"), "w1")
    monkeypatch.setattr(Allocation.objects, "create", creating)
    seconds_later(monkeypatch, slot_builds.START_HOLD + 80)
    due.arm_from_store()
    for _ in range(3):
        slot_build_timers_fired()

    assert on_demand.in_slot(1).stood is None and on_demand.in_slot(1).ensured == [], (
        "fourth review r190: the platform built a range for an allocation that was never saved")
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE and not Allocation.objects.exists()


def test_an_unknown_wargame_is_refused_by_path(as_learner, cloud):
    refused(as_learner.post("/api/allocations/", {"wargame": "nowhere"}, format="json"), 400, "unknown_wargame",
            path="wargame")


def test_a_press_takes_a_range_rebuilt_for_its_wargame_and_opens_it_not_ready(as_learner, cloud, settings):
    allocation = allocations.open_allocation(None, "w1")
    allocations.close_allocation(allocation)

    answer = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    assert answer.status_code == 201 and answer.json()["slot"] == 1 and answer.json()["ready"] is False
    assert cloud.in_slot(1).resets == 1 and cloud.in_slot(1).ensured == [], "the rebuild already running is not started twice"


def test_a_slot_is_not_offered_while_its_stack_is_being_torn_down(db, cloud, monkeypatch):
    allocation = allocations.open_allocation(None, "w1")
    slot = cloud.in_slot(1)
    tearing_down = slot.reset_slot
    ready_meanwhile = []

    def torn_down():
        ready_meanwhile.append(sandbox.slot_ready(1))
        return tearing_down()

    monkeypatch.setattr(slot, "reset_slot", torn_down)
    allocations.close_allocation(allocation)

    assert ready_meanwhile == [False]
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.BUILDING


def test_a_close_lets_a_waf_replay_on_its_range_finish_before_it_returns_the_slot(db, cloud, monkeypatch):
    allocation = allocations.open_allocation(None, "w1")
    slot = cloud.in_slot(1)
    tearing_down = slot.reset_slot
    order = []

    def the_replay_holding_the_scratch_finishes(allocation_id, engine):
        order.append(("scratch let go", allocation_id, engine))

    def torn_down():
        order.append(("slot returned",))
        return tearing_down()

    monkeypatch.setattr(ruletest, "wait_until_free", the_replay_holding_the_scratch_finishes)
    monkeypatch.setattr(slot, "reset_slot", torn_down)
    allocations.close_allocation(allocation)

    assert order == [("scratch let go", allocation.pk, "waf"), ("slot returned",)], (
        "review of wave 4: a replay still running on the range when its slot is returned may test on the next "
        "range built in that slot")


def test_closing_an_allocation_ends_its_rounds_and_the_slot_s_build_timer_builds_it_again(
        as_operator, cloud, allocation, learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)

    answer = as_operator.post(f"/api/allocations/{allocation.pk}/close/")
    found.refresh_from_db()

    assert answer.status_code == 200 and found.phase == "ended" and found.end_reason == "ended_by_operator"
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.BUILDING
    slot_build_timers_fired()
    slot_build_timers_fired()
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.IDLE
    assert cloud.in_slot(1).ensured and cloud.in_slot(1).configured == 1


def test_returning_a_range_answers_before_the_round_s_last_read_and_resets_the_slot_only_after_it(
        as_operator, cloud, allocation, learner, other, settings, monkeypatch):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    settings.READ_IN_BACKGROUND = True
    behind = []
    monkeypatch.setattr(allocations.threading, "Thread",
                        lambda target, args, daemon, **named: type("Held", (), {"start": lambda self: behind.append((target, args))})())
    read = []
    monkeypatch.setattr(service, "end_reads", lambda one, wait=False: read.append(cloud.in_slot(1).resets))

    answer = as_operator.post(f"/api/allocations/{allocation.pk}/close/")
    found.refresh_from_db()

    assert answer.status_code == 200 and answer.json()["closed"] is not None, (
        "review r49 B3: the return waited for the ended round's last read before it answered")
    assert found.phase == "ended" and read == [] and cloud.in_slot(1).resets == 0
    assert slot_builds.held_while_closing(sandbox.store(), 1)
    [(allocation_id, closed, holding, rebuild)] = [
        args for target, args in behind if target is allocations.finish_closing_behind]
    allocations.finish_closing(Allocation.objects.get(pk=allocation_id), closed, holding, rebuild)
    assert read == [0] and cloud.in_slot(1).resets == 1
    assert slot_builds.standing(sandbox.store(), 1).state == slot_builds.BUILDING


def test_a_heartbeat_pushes_the_expiry_and_a_closed_allocation_takes_none(as_operator, allocation):
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=timezone.now() + timedelta(minutes=1))

    moved = as_operator.post(f"/api/allocations/{allocation.pk}/heartbeat/").json()["expires_at"]
    allocations.close_allocation(allocation)

    assert datetime.fromisoformat(moved.replace("Z", "+00:00")) > timezone.now() + timedelta(minutes=20)
    refused(as_operator.post(f"/api/allocations/{allocation.pk}/heartbeat/"), 409, "allocation_closed")


def test_a_heartbeat_never_moves_an_expiry_earlier(as_operator, allocation):
    later = timezone.now() + timedelta(hours=2)
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=later)

    as_operator.post(f"/api/allocations/{allocation.pk}/heartbeat/")

    assert Allocation.objects.get(pk=allocation.pk).expires_at == later


def test_a_player_heartbeats_the_allocation_but_cannot_close_it_or_end_the_round(browser, allocation, learner, other):
    found = pvp(allocation, other, learner)
    browser.force_authenticate(other)

    assert browser.post(f"/api/allocations/{allocation.pk}/heartbeat/").status_code == 200
    refused(browser.post(f"/api/allocations/{allocation.pk}/close/"), 403, "not_operator")
    refused(browser.post(url(found, "end/")), 403, "not_operator")
    refused(browser.post(url(found, "start/")), 403, "not_operator")


def test_the_round_says_whether_the_viewer_operates_its_allocation(as_operator, browser, allocation, learner, other):
    found = pvp(allocation, other, learner)
    by_operator = as_operator.get(url(found)).json()
    browser.force_authenticate(other)
    by_player = browser.get(url(found)).json()

    assert by_operator["operated"] is True
    assert by_player["operated"] is False


def test_asking_for_a_slot_closes_an_allocation_past_its_limit_and_starts_building_its_slot_again(
        as_learner, cloud, allocation, learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=timezone.now() - timedelta(seconds=1))

    as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    found.refresh_from_db()
    assert Allocation.objects.get(pk=allocation.pk).closed is not None and found.end_reason == "allocation_expired"
    assert slot_builds.standing(sandbox.store(), allocation.slot).state == slot_builds.BUILDING


@pytest.mark.waits_for_the_range_s_logs
def test_a_press_closes_an_expired_allocation_without_waiting_for_its_round_s_late_logs(
        as_learner, cloud, allocation, learner, other, settings, monkeypatch, make_user):
    allocations.open_allocation(make_user("holder"), "w2")
    found = pvp(allocation, other, learner)
    service.start_round(found)
    service.end_round(Round.objects.get(pk=found.pk), "time_limit")
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    settings.READ_IN_BACKGROUND, settings.LOGS_WAIT_SECONDS = True, 300
    caught_up, paused, behind = [False], [], []
    monkeypatch.setattr(command_log, "relayed_since", lambda slot, since: caught_up[0])

    def the_logs_arrive():
        paused.append(threading.current_thread().name)
        caught_up[0] = True

    class HeldThread:
        def __init__(self, target, args, daemon, **named):
            self.target, self.args = target, args

        def start(self):
            behind.append((self.target, self.args))

    monkeypatch.setattr(service, "pause_for_logs", the_logs_arrive)
    monkeypatch.setattr(allocations.threading, "Thread", HeldThread)

    pressed = as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    refused(pressed, 503, "range_quota_full")
    assert Allocation.objects.get(pk=allocation.pk).closed is not None
    assert slot_builds.held_while_closing(sandbox.store(), allocation.slot), (
        "the expired allocation's slot stays held until its close has waited for the logs behind the press")
    assert paused == [], (
        "user-orders #242 6c: the press closed the expired allocation on its own request thread and waited there for the "
        "ended round's logs, up to CR_JUDGE_AFTER_SECONDS plus CR_LOGS_WAIT_SECONDS")
    [(allocation_id, closed, holding, rebuild)] = [
        args for target, args in behind if target is allocations.finish_closing_behind]
    allocations.finish_closing(Allocation.objects.get(pk=allocation_id), closed, holding, rebuild)
    assert paused == [threading.current_thread().name], "the close still waits for the logs, off the press"


class HeldThread:
    def __init__(self, target, args, daemon, **named):
        self.target, self.args = target, args
        HeldThread.started.append(self)

    def start(self):
        pass


def an_expired_allocation_whose_round_waits_for_late_logs(allocation, other, learner, settings, monkeypatch):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    service.end_round(Round.objects.get(pk=found.pk), "time_limit")
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    settings.READ_IN_BACKGROUND, settings.LOGS_WAIT_SECONDS = True, 300
    caught_up, paused = [False], []
    monkeypatch.setattr(command_log, "relayed_since", lambda slot, since: caught_up[0])

    def the_logs_arrive():
        paused.append(threading.current_thread().name)
        caught_up[0] = True

    monkeypatch.setattr(service, "pause_for_logs", the_logs_arrive)
    HeldThread.started = []
    monkeypatch.setattr(allocations.threading, "Thread", HeldThread)
    return paused


def finished_behind(paused) -> None:
    [held] = [one for one in HeldThread.started if one.target is allocations.finish_closing_behind]
    allocation_id, closed, holding, rebuild = held.args
    allocations.finish_closing(Allocation.objects.get(pk=allocation_id), closed, holding, rebuild)
    assert paused == [threading.current_thread().name], "the close still waits for the logs, off the request"


@pytest.mark.waits_for_the_range_s_logs
def test_a_heartbeat_closes_its_expired_allocation_without_waiting_for_its_round_s_late_logs(
        as_operator, cloud, allocation, learner, other, settings, monkeypatch):
    paused = an_expired_allocation_whose_round_waits_for_late_logs(allocation, other, learner, settings, monkeypatch)

    refused(as_operator.post(f"/api/allocations/{allocation.pk}/heartbeat/"), 409, "allocation_closed")

    assert Allocation.objects.get(pk=allocation.pk).closed is not None
    assert slot_builds.held_while_closing(sandbox.store(), allocation.slot), (
        "the expired allocation's slot stays held until its close has waited for the logs behind the heartbeat")
    assert paused == [], (
        "a heartbeat closed its expired allocation on its own request thread and waited there for the ended round's "
        "logs, up to CR_JUDGE_AFTER_SECONDS plus CR_LOGS_WAIT_SECONDS")
    finished_behind(paused)


@pytest.mark.waits_for_the_range_s_logs
def test_a_staff_try_that_finds_its_range_expired_closes_it_without_waiting_for_its_round_s_late_logs(
        cloud, allocation, learner, other, settings, monkeypatch):
    paused = an_expired_allocation_whose_round_waits_for_late_logs(allocation, other, learner, settings, monkeypatch)

    assert trials.still_open(Allocation.objects.get(pk=allocation.pk)) is False

    assert slot_builds.held_while_closing(sandbox.store(), allocation.slot)
    assert paused == [], "trials.still_open closed the expired range on the request thread and waited for its logs"
    finished_behind(paused)


def test_staff_create_a_bot_round_and_see_the_token_once(as_staff, allocation, problem, learner):
    answer = as_staff.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "problem": problem.pk, "matchup": "def_vs_bot",
        "players": {"attack": {"bot": {"name": "claude"}}, "defence": {"username": learner.username}}}, format="json")

    assert answer.status_code == 201, answer.content
    made = answer.json()
    player = Player.objects.get(round_id=made["round"], side="attack")
    assert player.client == "bot" and player.token_hash == player_tokens.hashed(made["bot_tokens"]["attack"])
    assert sorted(one["side"] for one in made["players"]) == ["attack", "defence"]
    assert "bot_tokens" not in as_staff.get(url(Round.objects.get(pk=made["round"]))).json()


@pytest.mark.parametrize("matchup, players, status, code, path", [
    ("atk_vs_bot", {}, 400, "matchup_not_allowed", "matchup"),
    ("def_vs_bot", {"attack": {"username": "nobody"}, "defence": {"open": True}}, 400, "invalid_choice", "players.attack"),
    ("pvp", {"attack": {"username": "nobody"}, "defence": {"open": True}}, 400, "unknown_account", "players.attack.username"),
])
def test_a_round_the_problem_or_matchup_does_not_allow_is_refused(as_operator, allocation, problem, matchup, players,
                                                                  status, code, path):
    published(problem)
    asked = {"matchup": matchup, "players": players, **({} if matchup == "pvp" else {"problem": problem.pk})}
    refused(as_operator.post(f"/api/allocations/{allocation.pk}/rounds/", asked, format="json"),
            status, code, path=path)


def test_an_inactive_account_cannot_be_a_player(as_operator, allocation, learner):
    learner.is_active = False
    learner.save(update_fields=["is_active"])
    refused(as_operator.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": "pvp",
        "players": {"attack": {"username": learner.username}, "defence": {"open": True}}}, format="json"),
        400, "unknown_account", path="players.attack.username")


def test_a_round_says_when_its_final_judge_runs_once_it_has_ended(as_staff, allocation, problem, learner, settings):
    settings.JUDGE_AFTER_SECONDS = 45
    made = as_staff.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "problem": problem.pk, "matchup": "def_vs_bot",
        "players": {"attack": {"bot": {"name": "claude"}}, "defence": {"username": learner.username}}}, format="json").json()
    running = as_staff.get(f"/api/rounds/{made['round']}/").json()
    ended = timezone.now().replace(microsecond=0)
    Round.objects.filter(pk=made["round"]).update(phase="ended", ended=ended)

    shown = as_staff.get(f"/api/rounds/{made['round']}/").json()

    assert running["judge_at"] is None
    assert datetime.fromisoformat(shown["judge_at"]) == ended + timedelta(seconds=45), (
        "review r31 B1: the result said 판정 대기 with no time left")


def test_a_round_past_its_time_limit_or_ending_says_its_judge_time_before_it_reads_ended(as_staff, allocation, problem,
                                                                                          learner, settings):
    settings.JUDGE_AFTER_SECONDS = 30
    made = as_staff.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "problem": problem.pk, "matchup": "def_vs_bot",
        "players": {"attack": {"bot": {"name": "claude"}}, "defence": {"username": learner.username}}}, format="json").json()
    limit = timezone.now().replace(microsecond=0) - timedelta(seconds=5)
    Round.objects.filter(pk=made["round"]).update(phase="running", ends_at=limit, ended=None)
    past_limit = as_staff.get(f"/api/rounds/{made['round']}/").json()
    asked = timezone.now().replace(microsecond=0) - timedelta(seconds=2)
    Round.objects.filter(pk=made["round"]).update(ends_at=asked + timedelta(minutes=10), ending_since=asked)
    ending = as_staff.get(f"/api/rounds/{made['round']}/").json()
    found = Round.objects.get(pk=made["round"])

    assert datetime.fromisoformat(past_limit["judge_at"]) == limit + timedelta(seconds=30), (
        "review r45 C3: 판정 대기 had no number between the time limit and the first ended read")
    assert datetime.fromisoformat(ending["judge_at"]) == asked + timedelta(seconds=30)
    assert service.end_time(found) == asked


def test_players_are_shown_by_username_and_never_by_user_id(as_staff, allocation, problem, learner):
    made = as_staff.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "problem": problem.pk, "matchup": "def_vs_bot",
        "players": {"attack": {"bot": {"name": "claude"}}, "defence": {"username": learner.username}}}, format="json").json()

    shown = {player["side"]: player for player in as_staff.get(f"/api/rounds/{made['round']}/").json()["players"]}
    assert shown["defence"]["username"] == learner.username and shown["attack"]["username"] is None
    assert all("user" not in player and "user_id" not in player for player in shown.values())


def test_one_user_cannot_take_both_players_of_a_round(as_operator, allocation, learner):
    refused(as_operator.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": "pvp",
        "players": {"attack": {"username": learner.username}, "defence": {"username": learner.username}}}, format="json"),
        400, "same_account", path="players.defence.username")


def test_a_learner_who_opens_a_pvp_round_with_one_seat_open_takes_it(as_operator, allocation, learner, other):
    answer = as_operator.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": "pvp", "players": {"attack": {"open": True}, "defence": {"username": other.username}}}, format="json")

    assert answer.status_code == 201, answer.content
    seat = Player.objects.get(round_id=answer.json()["round"], side="attack")
    assert seat.user == learner, "review r20: the learner who made round 914 was not seated"


def test_a_learner_who_opens_a_pvp_round_names_their_own_seat(as_operator, allocation, learner):
    refused(as_operator.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": "pvp", "players": {"attack": {"open": True}, "defence": {"open": True}}}, format="json"),
        400, "creator_unseated", path="players")


def test_a_second_open_round_on_one_allocation_is_refused(allocation, learner, other):
    pvp(allocation, other, learner)

    with pytest.raises(errors.Conflict) as raised:
        pvp(allocation, other, learner)
    assert raised.value.code == "round_open"


@pytest.mark.parametrize("meanwhile, code", [
    (lambda allocation, staff: service.create_round(allocation, None, "sandbox", {}, by=staff), "round_open"),
    (lambda allocation, staff: allocations.close_allocation(allocation), "allocation_closed"),
], ids=["another_create", "a_close"])
def test_a_round_create_that_lands_while_another_creates_or_closes_on_its_allocation_is_refused(
        allocation, staff, monkeypatch, meanwhile, code):
    refuse_fallen = service.refuse_fallen

    def landed_meanwhile(held):
        refuse_fallen(held)
        monkeypatch.setattr(service, "refuse_fallen", refuse_fallen)
        meanwhile(allocation, staff)

    monkeypatch.setattr(service, "refuse_fallen", landed_meanwhile)
    with pytest.raises(errors.Conflict) as raised:
        service.create_round(allocation, None, "sandbox", {}, by=staff)

    assert raised.value.code == code
    assert Round.objects.filter(allocation=allocation).exclude(phase="ended").count() == (code == "round_open")


def test_joining_an_open_player_takes_it_once(browser, allocation, learner, other, make_user):
    found = service.create_round(allocation, None, "pvp", {"attack": {"open": True},
                                                            "defence": {"username": learner.username}}).round
    browser.force_authenticate(other)

    joined = browser.post(url(found, "players/attack/join/"))
    browser.force_authenticate(make_user("late"))
    late = browser.post(url(found, "players/attack/join/"))
    browser.force_authenticate(learner)
    crossed = browser.post(url(found, "players/attack/join/"))

    assert joined.status_code == 200 and Player.objects.get(round=found, side="attack").user == other
    refused(late, 409, "player_taken")
    refused(crossed, 409, "already_playing")
    assert kinds(found).count("player.joined") == 2


def test_a_round_whose_allocation_was_closed_under_it_does_not_start(allocation, learner, other):
    found = pvp(allocation, other, learner)
    Allocation.objects.filter(pk=allocation.pk).update(closed=timezone.now())
    assert sandbox.slot_ready(allocation.slot)

    with pytest.raises(errors.Conflict) as raised:
        service.start_round(service.round_of(found.pk))

    assert raised.value.code == "allocation_closed"
    assert Round.objects.get(pk=found.pk).phase == "created"


def test_a_start_whose_problem_moved_to_an_unchecked_wargame_is_refused_and_the_round_stays_created(
        as_operator, allocation, problem, learner):
    found = driven(allocation, problem, learner)
    unchecked = stored_wargames.create(examples.exported("w2"))
    content.save_document(factories.round_problem({"wargame": unchecked.pk}), problem.revision, problem_id=problem.pk)

    refused(as_operator.post(url(found, "start/")), 400, "wargame_not_checked")

    assert Round.objects.get(pk=found.pk).phase == "created"


def test_a_round_with_an_open_player_does_not_start(as_operator, allocation, learner):
    found = service.create_round(allocation, None, "pvp", {"attack": {"open": True},
                                                            "defence": {"username": learner.username}}).round

    refused(as_operator.post(url(found, "start/")), 409, "players_open")


def test_starting_freezes_the_snapshot_applies_the_posture_takes_the_baseline_and_fills_the_pool(
        as_operator, cloud, allocation, problem, learner, other):
    found = driven(allocation, problem, learner)

    answer = as_operator.post(url(found, "start/"))
    found.refresh_from_db()

    assert answer.json() == {"phase": "running"}
    assert found.snapshot["problem"]["revision"] == problem.revision and found.baseline
    assert found.ends_at - found.started == timedelta(seconds=900)
    [loaded] = cloud.in_slot(1).edge.matching("nft -f -")
    held = found.traffic["addresses"]["attacker"]
    pooled = sorted(held.values(), key=ipaddress.ip_address)
    assert loaded.stdin.splitlines()[2] == f"add element ip edge pool {{ {', '.join(pooled)} }}"
    assert all(ipaddress.ip_address(held[origin]) in ipaddress.ip_network(f"{fixed}/24", strict=False)
               for origin, fixed in zip(("ru", "us", "br"), RU_US_BR))
    assert fakerange.RU not in pooled, "the fixed next hop is never an origin (user-orders #164)"
    assert all(cloud.in_slot(1).box.matching(f"{one}/32") for one in pooled)
    served = [one for placed in found.traffic["addresses"]["customers"].values() for one in placed]
    assert len(served) == 3 and not set(served) & set(pooled)
    assert all(cloud.in_slot(1).customers.matching(f"{one}/32") for one in served)
    assert cloud.in_slot(1).defence.gateway.files[CRS_SETUP] == factories.WAF_FILES[CRS_SETUP] + "SecRuleEngine DetectionOnly\n"
    assert [(one.version, one.source) for one in rules.versions(found, "waf")] == [(1, "setup")]
    shown = kinds(found)
    assert shown.index("round.starting") < shown.index("round.started"), (
        "review r53 W1: the other seat learned of the start only from its next round read")
    refused(as_operator.post(url(found, "start/")), 409, "round_started")


def test_a_start_that_failed_after_the_draw_keeps_the_same_origins_when_pressed_again(
        monkeypatch, as_operator, cloud, allocation, problem, learner):
    found = driven(allocation, problem, learner)
    first_fill = origins.fill_pool

    def fill_then_fail(one):
        first_fill(one)
        raise sandbox.unavailable()

    monkeypatch.setattr(origins, "fill_pool", fill_then_fail)
    as_operator.post(url(found, "start/"))
    found.refresh_from_db()
    drawn = dict(found.traffic["addresses"]["attacker"])
    monkeypatch.setattr(origins, "fill_pool", first_fill)

    assert as_operator.post(url(found, "start/")).json() == {"phase": "running"}
    found.refresh_from_db()
    assert found.traffic["addresses"]["attacker"] == drawn
    assert sorted(Origin.objects.filter(round=found).values_list("ip", flat=True)) == sorted(drawn.values())


def test_a_start_opens_the_slot_s_connections_first_and_answers_running_without_waiting_for_kibana(
        monkeypatch, settings, cloud, allocation, problem, learner):
    import threading

    settings.READ_IN_BACKGROUND = True
    found = driven(allocation, problem, learner)
    order, kibana_may_finish = [], threading.Event()
    monkeypatch.setattr(sandbox, "connect_ahead", lambda held: order.append(("connect", held.slot)) or [])
    monkeypatch.setattr(rules, "apply_posture", lambda one: order.append(("posture", one.pk)))

    def slow_kibana(one, again=True):
        kibana_may_finish.wait(5)
        order.append(("kibana", one.pk))
        return True

    monkeypatch.setattr(service.kibana_gate, "prepare_kibana", slow_kibana)
    started = service.start_round(found)

    assert started.phase == "running"
    assert order[:2] == [("connect", allocation.slot), ("posture", found.pk)]
    assert ("kibana", found.pk) not in order
    kibana_may_finish.set()


def test_the_kibana_thread_closes_its_own_database_connection_and_an_in_line_prepare_leaves_the_caller_s_open(
        monkeypatch, settings):
    from types import SimpleNamespace

    prepared, closed, finished = [], [], threading.Event()
    monkeypatch.setattr(service.kibana_gate, "prepare_kibana",
                        lambda one, again=True: prepared.append((one.pk, threading.current_thread().name)))

    def close():
        closed.append(threading.current_thread().name)
        finished.set()

    monkeypatch.setattr(service, "connection", SimpleNamespace(close=close))
    settings.READ_IN_BACKGROUND = False
    service.prepare_kibana_apart(SimpleNamespace(pk=7))
    settings.READ_IN_BACKGROUND = True
    service.prepare_kibana_apart(SimpleNamespace(pk=8))

    assert finished.wait(5), "the kibana thread left its database connection open"
    assert prepared == [(7, threading.current_thread().name), (8, "kibana-8")]
    assert closed == ["kibana-8"]


def test_the_round_clock_starts_once_the_range_is_set_up_not_at_the_start_request(
        monkeypatch, cloud, allocation, problem, learner):
    from scoring import baseline as referee

    found = driven(allocation, problem, learner)
    asked = timezone.now()
    took_baseline = referee.take_baseline

    def slow_baseline(*given, **named):
        made = took_baseline(*given, **named)
        monkeypatch.setattr(service.timezone, "now", lambda: asked + timedelta(seconds=60))
        return made

    monkeypatch.setattr(referee, "take_baseline", slow_baseline)
    service.start_round(found)
    found.refresh_from_db()

    assert found.started == asked + timedelta(seconds=60)
    assert found.ends_at == found.started + timedelta(seconds=900)


def test_both_seats_count_the_start_from_the_press_which_the_running_clock_never_moves(
        monkeypatch, as_operator, cloud, allocation, problem, learner):
    from scoring import baseline as referee

    found = driven(allocation, problem, learner)
    pressed = timezone.now()
    monkeypatch.setattr(service.timezone, "now", lambda: pressed)
    seen = []
    took_baseline = referee.take_baseline

    def baseline_then_look(*given, **named):
        seen.append(as_operator.get(url(found, "")).json()["starting_since"])
        made = took_baseline(*given, **named)
        monkeypatch.setattr(service.timezone, "now", lambda: pressed + timedelta(seconds=40))
        seen.append(as_operator.get(url(found, "")).json()["starting_since"])
        return made

    monkeypatch.setattr(referee, "take_baseline", baseline_then_look)
    service.start_round(found)

    assert [datetime.fromisoformat(one.replace("Z", "+00:00")) for one in seen] == [pressed, pressed], (
        "review r55 S1: the starting count went backwards when the running clock reset `started`")
    assert as_operator.get(url(found, "")).json()["starting_since"] is None
    assert log.last_body(found.pk, "round.starting") == {"started": pressed.isoformat()}


def test_the_round_end_timer_ends_a_round_at_its_limit_when_no_request_reads_it(settings, cloud, allocation, problem,
                                                                                 learner):
    settings.READ_IN_BACKGROUND = False
    found = driven(allocation, problem, learner)
    service.start_round(found)
    Round.objects.filter(pk=found.pk).update(started=timezone.now() - timedelta(seconds=901),
                                             ends_at=timezone.now() - timedelta(seconds=1))

    due.arm_from_store()
    deadlines.timers.run_due()
    found.refresh_from_db()

    assert (found.phase, found.end_reason) == ("ended", "time_limit")


def test_a_second_ender_of_a_round_past_its_limit_leaves_the_ending_to_the_first(monkeypatch, allocation, problem,
                                                                                 learner):
    found = driven(allocation, problem, learner)
    service.start_round(found)
    Round.objects.filter(pk=found.pk).update(started=timezone.now() - timedelta(seconds=901),
                                             ends_at=timezone.now() - timedelta(seconds=1))
    cut, second = [], []
    cut_off = service.cut_attacker

    def another_ender_meanwhile(one):
        cut.append(one.pk)
        if not second:
            second.append(service.end_if_due(Round.objects.select_related("allocation").get(pk=one.pk)).phase)
        cut_off(one)

    monkeypatch.setattr(service, "cut_attacker", another_ender_meanwhile)
    due.end_at_limit(found.pk)
    found.refresh_from_db()

    assert (second, found.phase, found.end_reason) == (["running"], "ended", "time_limit")
    assert (kinds(found).count("round.ending"), len(cut)) == (1, 1), (
        "the second ender ended the round again: a second round.ending and a second cut-off")


def test_a_target_change_after_the_read_s_look_and_before_the_third_mistake_stays_the_attacker_s_loss(
        cloud, learner, other, settings, monkeypatch):
    from scoring.models import ObjectiveLoss
    from training.models import Mistake

    settings.READ_IN_BACKGROUND = False
    held = allocations.open_allocation(learner, "w2")
    target = cloud.in_slot(held.slot).target = check_runner()
    found = pvp(held, other, learner)
    service.start_round(found)

    def three_mistakes_while_the_target_changes(one):
        target.answer(JUDGE_CHECK, json.dumps({"lost": [
            {"objective": "rogue_admin", "at": timezone.now().isoformat(), "evidence": "user 2 became administrator"}]}))
        for version in range(Mistake.objects.filter(round=one).count() + 1, 4):
            Mistake.objects.create(round=one, side="defence", kind="customer_denied", engine="waf", version=version,
                                   sha="", addresses=["73.0.0.11"], at=timezone.now())
        return False

    monkeypatch.setattr(service, "terminal_reloads", three_mistakes_while_the_target_changes)
    service.read_logs(Round.objects.select_related("allocation").get(pk=found.pk))
    service.end_if_due(Round.objects.select_related("allocation").get(pk=found.pk))
    found.refresh_from_db()

    assert (found.phase, found.end_reason, found.ending_since) == ("ended", "defender_failed", None)
    assert {one.key: one.penalty for one in ObjectiveLoss.objects.filter(round=found)} == {
        "corp-rogue-admin": False, "corp-self-registration": True, "corp-content-overwrite": True}, (
        "DECISIONS 2026-12-02: a defender failure's penalty losses are written after the target's ground truth is read")


def test_a_staff_edit_mid_round_changes_nothing_in_the_running_round(allocation, problem, learner, other):
    from training.content import problems as content

    found = driven(allocation, problem, learner)
    service.start_round(found)
    document = content.export(problem.pk)
    document["problem"]["title"] = "Edited later"
    content.save_document(document, base_revision=problem.revision, problem_id=problem.pk)
    found.refresh_from_db()

    assert found.snapshot["problem"]["title"] == "Placeholder round"


def test_a_failed_start_leaves_the_round_created_to_try_again(monkeypatch, allocation, learner, other):
    from scoring import baseline as referee

    found = pvp(allocation, other, learner)

    def unreachable(*given, **named):
        raise errors.Unavailable(code="ground_truth_unavailable")

    monkeypatch.setattr(referee, "take_baseline", unreachable)
    with pytest.raises(errors.Unavailable):
        service.start_round(found)
    found.refresh_from_db()

    assert found.phase == "created" and found.started is None
    assert log.last_body(found.pk, "round.start_refused") == {}, (
        "the other player's page went on counting the seconds of a start that was refused")


def test_a_w1_allocation_where_an_objective_fell_starts_another_scored_round(as_learner, allocation, learner, other):
    from scoring.models import ObjectiveLoss

    found = pvp(allocation, other, learner)
    service.start_round(found)
    ObjectiveLoss.objects.create(round=found, key="board-auth-user-admin", name="admin", achieved_at=timezone.now())
    service.end_round(found, "ended_by_operator")

    assert as_learner.get(f"/api/allocations/{allocation.pk}/").json()["objective_fallen"] is False
    assert pvp(allocation, other, learner).phase == "created"


def test_a_w2_allocation_where_an_objective_fell_says_so_and_starts_no_new_scored_round(
        as_learner, cloud, learner, other):
    from scoring.models import ObjectiveLoss

    held = allocations.open_allocation(learner, "w2")
    assert as_learner.get(f"/api/allocations/{held.pk}/").json()["objective_fallen"] is False
    found = pvp(held, other, learner)
    service.start_round(found)
    ObjectiveLoss.objects.create(round=found, key="corp-rogue-admin", name="admin", achieved_at=timezone.now())
    service.end_round(found, "ended_by_operator")

    assert as_learner.get(f"/api/allocations/{held.pk}/").json()["objective_fallen"] is True
    with pytest.raises(errors.Conflict) as raised:
        pvp(held, other, learner)
    assert raised.value.code == "objective_fallen"


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_a_player_forfeits_and_the_round_ends_by_its_side(browser, allocation, learner, other, side):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    browser.force_authenticate({"attack": other, "defence": learner}[side])

    answer = browser.post(url(found, f"{side}/forfeit/"))

    assert answer.status_code == 200 and answer.json()["reason"] == f"forfeit_{side}"
    refused(browser.post(url(found, f"{side}/forfeit/")), 409, "round_closed")
    last = log.after(found.pk, 0, log.Viewer(staff=True)).events[-1]
    assert (last["kind"], last["body"]["reason"]) == ("round.ended", f"forfeit_{side}")


def test_the_operator_ends_a_round_once(as_operator, allocation, learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)

    first = as_operator.post(url(found, "end/")).json()
    second = as_operator.post(url(found, "end/")).json()

    assert first == second and first["reason"] == "ended_by_operator"
    assert kinds(found).count("round.ended") == 1


def test_an_operator_end_while_the_platform_ends_the_round_is_refused_and_the_platform_s_reason_stays(
        monkeypatch, as_operator, allocation, learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    Round.objects.filter(pk=found.pk).update(started=timezone.now() - timedelta(minutes=1))
    monkeypatch.setattr(service, "read_logs", lambda *given, **named: None)
    monkeypatch.setattr(service.round_rules, "ended", lambda state: "defender_failed")
    pressed = []

    def press_end_once(closing):
        if not pressed:
            pressed.append(None)
            pressed[0] = as_operator.post(url(found, "end/"))

    monkeypatch.setattr(service, "cut_attacker", press_end_once)
    service.end_if_due(Round.objects.get(pk=found.pk))

    refused(pressed[0], 409, "round_closed")
    assert Round.objects.get(pk=found.pk).end_reason == "defender_failed"
    assert kinds(found).count("round.ending") == 1


def test_closing_the_range_while_the_platform_ends_its_round_waits_for_that_end(
        monkeypatch, browser, allocation, learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    assert service.mark_ending(found)
    finished_by_the_platform = []

    def platform_finishes(found_, since, until):
        finished_by_the_platform.append(True)
        service.finish(Round.objects.get(pk=found.pk), "defender_failed", ending=True)

    monkeypatch.setattr(service, "wait_for_change", platform_finishes)
    browser.force_authenticate(learner)

    answer = browser.post(f"/api/allocations/{allocation.pk}/close/")

    assert answer.status_code == 200, answer.content
    assert finished_by_the_platform and Round.objects.get(pk=found.pk).end_reason == "defender_failed"
    assert kinds(found).count("round.ending") == 0


@pytest.mark.parametrize("closed_by", ["the learner", "expiry"])
def test_closing_the_range_of_a_round_whose_end_was_left_a_minute_ago_closes_it_without_waiting(
        monkeypatch, browser, allocation, learner, other, closed_by):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    Round.objects.filter(pk=found.pk).update(ending_since=timezone.now() - timedelta(minutes=1))

    def waited(found_, since, until):
        raise AssertionError("review of r203 f1: closing the range waited up to 5 minutes for an end its process left")

    monkeypatch.setattr(service, "wait_for_change", waited)
    if closed_by == "expiry":
        Allocation.objects.filter(pk=allocation.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        allocations.expire()
    else:
        browser.force_authenticate(learner)
        answer = browser.post(f"/api/allocations/{allocation.pk}/close/")
        assert answer.status_code == 200, answer.content

    assert Round.objects.get(pk=found.pk).phase == "ended"


def test_a_round_ended_by_hand_names_the_account_and_whether_it_opened_the_range_or_is_staff(
        browser, allocation, learner, other, staff):
    from training.models import RoundRecord
    from training.round import records

    by_staff = pvp(allocation, other, learner)
    service.start_round(by_staff)
    browser.force_authenticate(staff)
    browser.post(url(by_staff, "end/"))
    shown = browser.get(url(by_staff)).json()
    by_opener = pvp(allocation, other, learner)
    service.start_round(by_opener)
    browser.force_authenticate(learner)
    browser.post(f"/api/allocations/{allocation.pk}/close/")
    Round.objects.filter(pk=by_staff.pk).update(judged_at=timezone.now())
    records.keep(Round.objects.get(pk=by_staff.pk))

    assert (shown["ended_by"], shown["ended_by_role"]) == (staff.username, "staff")
    assert (Round.objects.get(pk=by_opener.pk).ended_by, Round.objects.get(pk=by_opener.pk).ended_by_role) == (
        learner.username, "opener")
    kept = RoundRecord.objects.get(round_number=by_staff.pk)
    assert (kept.ended_by, kept.ended_by_role) == (staff.username, "staff")


def test_a_round_reads_as_ending_from_the_end_request_until_it_has_ended(monkeypatch, as_operator, allocation,
                                                                         learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    seen = {}

    def read_while_closing(closing):
        seen["round"] = as_operator.get(url(found, "")).json()
        seen["line"] = as_operator.get(f"/api/allocations/{allocation.pk}/").json()["rounds"][0]

    monkeypatch.setattr(service, "cut_attacker", read_while_closing)
    as_operator.post(url(found, "end/"))
    after = as_operator.get(url(found, "")).json()

    assert seen["round"]["phase"] == "running" and seen["round"]["ending"] is True
    assert seen["line"]["phase"] == "running" and seen["line"]["ending"] is True
    assert after["phase"] == "ended" and after["ending"] is False


def test_a_forfeited_round_reads_as_ending_until_its_end_reads_are_done(allocation, learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    service.close_round(found, "forfeit_attack")

    before = Round.objects.get(pk=found.pk)
    shown_before = (before.phase, service.is_ending(before))
    service.end_reads(before)
    after = Round.objects.get(pk=found.pk)

    assert shown_before == ("ended", True)
    assert (after.phase, service.is_ending(after)) == ("ended", False)


def test_the_result_shows_before_the_terminals_are_revoked_since_the_attacker_is_already_cut_off(
        monkeypatch, allocation, learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    service.close_round(found, "forfeit_attack")
    seen = []
    monkeypatch.setattr(service, "revoke_access",
                        lambda one: seen.append(service.is_ending(Round.objects.get(pk=one.pk))))

    service.end_reads(Round.objects.get(pk=found.pk))

    assert seen == [False], "round 930: revoking took 2.8 s of the 14.5 s the result page waited"


def test_an_end_request_left_unfinished_long_ago_no_longer_reads_as_ending(allocation, learner, other):
    found = pvp(allocation, other, learner)
    service.start_round(found)
    Round.objects.filter(pk=found.pk).update(ending_since=timezone.now() - service.END_ABANDONED - timedelta(seconds=1))
    found.refresh_from_db()

    assert service.is_ending(found) is False


def test_rounds_list_what_the_user_holds_and_what_is_joinable(browser, allocation, problem, learner, other, make_user):
    problem.published = True
    problem.save()
    made = service.create_round(allocation, problem.pk, "def_vs_bot",
                                {"attack": {"bot": {"name": "driven"}}, "defence": {"open": True}}).round
    browser.force_authenticate(make_user("stranger"))

    joinable = browser.get("/api/rounds/?state=joinable").json()
    mine = browser.get("/api/rounds/?mine=1").json()

    [listed] = joinable
    players = {one["side"]: one for one in listed["players"]}
    assert listed["round"] == made.pk and listed["problem_title"] == problem.title
    assert players["defence"]["username"] is None and players["defence"]["bot_name"] == ""
    assert players["attack"]["bot_name"] == "driven"
    assert mine == []


def test_open_rounds_list_only_what_the_user_holds_unless_staff(browser, allocation, learner, other, make_user,
                                                                staff):
    found = pvp(allocation, other, learner)
    browser.force_authenticate(make_user("stranger"))
    assert browser.get("/api/rounds/?state=open").json() == []
    browser.force_authenticate(learner)
    assert [one["round"] for one in browser.get("/api/rounds/?state=open").json()] == [found.pk]
    browser.force_authenticate(staff)
    assert [one["round"] for one in browser.get("/api/rounds/?state=open").json()] == [found.pk]


def test_learner_lists_leave_out_rounds_of_unpublished_problems_but_the_staff_open_list_keeps_them(
        browser, allocation, problem, learner, staff):
    hidden = service.create_round(allocation, problem.pk, "def_vs_bot",
                                  {"attack": {"bot": {"name": "driven"}}, "defence": {"open": True}}).round
    browser.force_authenticate(learner)
    assert browser.get("/api/rounds/?mine=1").json() == []
    assert browser.get("/api/rounds/?state=joinable").json() == []
    browser.force_authenticate(staff)
    assert browser.get("/api/rounds/?state=joinable").json() == []
    assert [one["round"] for one in browser.get("/api/rounds/?state=open").json()] == [hidden.pk]
    problem.published = True
    problem.save()
    browser.force_authenticate(learner)
    assert [one["round"] for one in browser.get("/api/rounds/?mine=1").json()] == [hidden.pk]


def test_a_round_ended_while_it_starts_stays_ended(monkeypatch, cloud, allocation, learner, other):
    from training.attack import origins

    found = pvp(allocation, other, learner)
    filled = origins.fill_pool

    def ended_meanwhile(one):
        filled(one)
        service.end_round(service.round_of(one.pk), "ended_by_operator")

    monkeypatch.setattr(origins, "fill_pool", ended_meanwhile)

    started = service.start_round(found)

    assert started.phase == "ended" and started.end_reason == "ended_by_operator"
    assert "round.started" not in kinds(found)
    assert not Round.objects.get(pk=found.pk).traffic.get("running")
    infra = cloud.in_slot(1).customers
    started_customers = infra.matching("systemctl start cr-customers.service")
    stopped_customers = infra.matching("systemctl stop cr-customers.service")
    assert not started_customers or (
        stopped_customers and infra.sent.index(stopped_customers[-1]) > infra.sent.index(started_customers[-1]))


def test_a_bot_token_of_an_ended_round_does_not_keep_the_allocation_alive(browser, allocation, problem, learner):
    made = service.create_round(allocation, problem.pk, "def_vs_bot",
                                {"attack": {"bot": {"name": "claude"}}, "defence": {"username": learner.username}})
    token = f"Bearer {made.bot_tokens['attack']}"
    assert browser.post(f"/api/allocations/{allocation.pk}/heartbeat/", HTTP_AUTHORIZATION=token).status_code == 200
    service.start_round(made.round)
    service.end_round(made.round, "ended_by_operator")

    refused(browser.post(f"/api/allocations/{allocation.pk}/heartbeat/", HTTP_AUTHORIZATION=token), 409, "round_closed")


def test_the_next_allocation_request_closes_an_expired_one_and_leaves_pruning_to_the_retention_timer(
        as_learner, cloud, make_user, settings):
    expired = allocations.open_allocation(make_user("away"), "w1")
    Allocation.objects.filter(pk=expired.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    old = allocations.open_allocation(make_user("gone"), "w2")
    Allocation.objects.filter(pk=old.pk).update(
        closed=timezone.now() - timedelta(minutes=settings.RETAIN_CLOSED_MINUTES + 1))

    as_learner.post("/api/allocations/", {"wargame": "w1"}, format="json")

    assert Allocation.objects.get(pk=expired.pk).closed is not None
    assert Allocation.objects.filter(pk=old.pk).exists()
    due.arm_from_store()
    deadlines.timers.run_due()
    assert not Allocation.objects.filter(pk=old.pk).exists()


def test_a_request_on_an_expired_allocation_closes_it_and_ends_its_round(as_operator, cloud, allocation,
                                                                        learner, other):
    found = service.start_round(pvp(allocation, other, learner))
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=timezone.now() - timedelta(seconds=1))

    refused(as_operator.post(f"/api/allocations/{allocation.pk}/heartbeat/"), 409, "allocation_closed")
    found.refresh_from_db()
    assert found.end_reason == "allocation_expired" and Allocation.objects.get(pk=allocation.pk).closed is not None


def test_a_pvp_round_opens_from_the_wargame_with_its_objectives_and_cases(cloud, allocation, learner, other, settings):
    settings.PVP_TIME_LIMIT_SECONDS = 1800
    found = service.start_round(pvp(allocation, other, learner))
    declared = content.read_wargame("w1")

    assert found.problem is None and found.snapshot["problem"] is None
    assert [one["key"] for one in found.snapshot["objectives"]] == [tier.key for tier in declared.objectives]
    assert found.snapshot["round"]["benign_cases"] == list(declared.benign_cases)
    assert found.snapshot["round"]["time_limit_s"] == 1800


@pytest.mark.parametrize("matchup, players, with_problem, code", [
    ("pvp", {"attack": {"open": True}, "defence": {"open": True}}, True, "problem_not_allowed"),
    ("def_vs_bot", {"attack": {"bot": {"name": "claude"}}, "defence": {"open": True}}, False, "required"),
])
def test_a_pvp_round_takes_no_problem_and_a_bot_round_needs_one(as_staff, allocation, problem, matchup, players,
                                                                with_problem, code):
    asked = {"matchup": matchup, "players": players, **({"problem": problem.pk} if with_problem else {})}

    refused(as_staff.post(f"/api/allocations/{allocation.pk}/rounds/", asked, format="json"), 400, code, path="problem")


def test_the_range_opener_or_staff_discards_a_round_that_never_started_and_no_one_else_can(
        browser, allocation, learner, other, staff):
    waiting = pvp(allocation, other, learner)
    browser.force_authenticate(other)
    refused(browser.post(url(waiting, "discard/")), 403, "not_operator")
    browser.force_authenticate(learner)

    answered = browser.post(url(waiting, "discard/"))

    assert answered.status_code == 204, "review r24 A8: the opener had to return the range to drop a waiting round"
    assert not Round.objects.filter(pk=waiting.pk).exists() and kinds(waiting) == []
    again = pvp(allocation, other, learner)
    browser.force_authenticate(staff)
    assert browser.post(url(again, "discard/")).status_code == 204
    started = pvp(allocation, other, learner)
    service.start_round(started)
    refused(browser.post(url(started, "discard/")), 409, "round_started")


def test_both_consoles_read_the_same_objectives_and_the_loot_form_while_the_round_waits_to_start(
        browser, allocation, other, make_user):
    defender = make_user("waiting-defender")
    waiting = pvp(allocation, other, defender)

    browser.force_authenticate(defender)
    blue = browser.get(url(waiting, "defence/state/")).json()
    browser.force_authenticate(other)
    red = browser.get(url(waiting, "attack/state/")).json()

    assert waiting.phase == "created"
    assert [one["name"] for one in blue["objectives"]] == [one["name"] for one in red["objectives"]] != [], (
        "review r37 B1: the blue waiting console's objectives card was empty while red showed three; the round "
        "snapshot was made only at start")
    assert red["takes_loot"] is True
    assert all(set(one) <= {"key", "name", "state", "penalty", "seen"} for one in blue["objectives"] + red["objectives"])


def test_reads_of_one_score_at_once_work_it_out_once_and_share_it(monkeypatch):
    import threading
    from types import SimpleNamespace

    waiting = []
    others_waiting = threading.Condition()

    class Counted(threading.Event):
        def wait(self, timeout=None):
            with others_waiting:
                waiting.append(True)
                others_waiting.notify_all()
            return super().wait(timeout)

    flight = service.Flight
    monkeypatch.setattr(service, "Flight", lambda: flight(done=Counted()))
    ended = SimpleNamespace(pk=9301, phase="ended", ending_since=None, ended=timezone.now(), read_at=None, judged_at=None)
    ending = SimpleNamespace(pk=9302, phase="running", ending_since=timezone.now(), ended=None, read_at=None,
                             judged_at=None)
    for found in (ended, ending):
        made, answers = [], []
        waiting.clear()

        def make():
            made.append(True)
            with others_waiting:
                others_waiting.wait_for(lambda: len(waiting) == 3, timeout=5)
            return "worked out"

        readers = [threading.Thread(target=lambda: answers.append(service.kept_while_settled(found, "score", make)))
                   for _ in range(4)]
        for reader in readers:
            reader.start()
        for reader in readers:
            reader.join(10)

        assert (len(made), answers) == (1, ["worked out"] * 4), (
            "review r53 W2: round 1069's score was worked out by every read at once, 10 to 16 s each")
        assert not service.making


def test_a_range_is_not_opened_for_a_wargame_deleted_after_its_name_was_checked(db, cloud, monkeypatch):
    from training.models import Wargame

    checked = content.wargame_ids()
    Wargame.objects.filter(pk="w2").update(deleted=timezone.now())
    monkeypatch.setattr(content, "wargame_ids", lambda: checked)

    with pytest.raises(errors.Invalid) as refusal:
        allocations.open_allocation(None, "w2")

    assert refusal.value.code == "unknown_wargame"
    assert not Allocation.objects.filter(wargame_id="w2").exists()
