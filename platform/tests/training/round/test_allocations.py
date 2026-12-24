from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from sandbox import service as sandbox
from sandbox import slot_builds
from sandbox.runner import RangeUnavailable
from telemetry import command_log
from tests.shape import refused
from tests.training.round.conftest import build_failed, keep_ready, pvp, slot_build_timers_fired, url
from training.content import problems as content
from training.content import trials
from training.defence import ruletest
from training.models import Allocation, Round, Wargame
from training.round import allocation as allocations
from training.round import deadlines, due
from training.round import lifecycle

ALLOCATIONS = "/api/allocations/"


def pressed(client, wargame: str):
    return client.post(ALLOCATIONS, {"wargame": wargame}, format="json")


def state(number: int) -> str:
    return slot_builds.standing(sandbox.store(), number).state


def at(shown: str) -> datetime:
    return datetime.fromisoformat(shown.replace("Z", "+00:00"))


def built() -> None:
    slot_build_timers_fired()
    slot_build_timers_fired()


@pytest.fixture
def on_demand(cloud):
    keep_ready({})
    cloud.standing_from_the_start = False
    return cloud


def test_a_press_opens_the_range_standing_ready_and_a_second_press_gives_the_same_one_back(as_learner, cloud, learner,
                                                                                          other):
    cloud.slots = 3
    cloud.in_slot(3).stood = "w1"
    somebody_else_s = allocations.open_allocation(other, "w1")

    first = pressed(as_learner, "w1")
    again = pressed(as_learner, "w1")

    assert (first.status_code, again.status_code) == (201, 200), (first.content, again.content)
    shown = first.json()
    assert shown["allocation"] == again.json()["allocation"] != somebody_else_s.pk
    assert (shown["slot"], shown["ready"], shown["wargame"]) == (3, True, "w1")
    assert Allocation.objects.get(pk=shown["allocation"]).opened_by == learner
    assert Allocation.objects.filter(closed=None).count() == 2


@pytest.mark.parametrize("round_under_way", [False, True])
def test_a_learner_holding_a_range_is_refused_another_wargame_and_staff_are_not(as_learner, cloud, learner, other,
                                                                               staff, round_under_way):
    held = allocations.open_allocation(learner, "w1")
    if round_under_way:
        pvp(held, learner, other)

    refusal = refused(pressed(as_learner, "w2"), 409, "range_held")
    as_learner.force_authenticate(staff)
    cloud.slots = 3

    assert refusal["params"] == {"allocation": held.pk, "wargame": "w1"}
    assert [pressed(as_learner, wargame).status_code for wargame in ("w2", "w1")] == [201, 201]


def test_staff_return_another_s_range_and_the_round_under_way_there_ends_in_their_name(as_staff, cloud, learner, other,
                                                                                       staff):
    held = allocations.open_allocation(learner, "w1")
    found = lifecycle.start_round(pvp(held, other, learner))

    answer = as_staff.post(f"{ALLOCATIONS}{held.pk}/close/")

    found.refresh_from_db()
    assert answer.status_code == 200 and answer.json()["closed"] is not None
    assert (found.phase, found.end_reason, found.ended_by, found.ended_by_role) == (
        "ended", "ended_by_operator", staff.username, "staff")


def test_my_allocations_list_each_range_i_hold_with_its_rounds_and_how_many_of_them_have_ended(as_learner, cloud, learner,
                                                                                         other):
    empty = allocations.open_allocation(learner, "w1")
    played = allocations.open_allocation(learner, "w2")
    ended = pvp(played, learner, other)
    Round.objects.filter(pk=ended.pk).update(phase="ended", ended=timezone.now())
    waiting = pvp(played, learner, other)

    mine = as_learner.get(ALLOCATIONS).json()
    as_learner.force_authenticate(other)

    assert [(one["allocation"], [each["round"] for each in one["rounds"]], one["ended_rounds"]) for one in mine] == [
        (empty.pk, [], 0), (played.pk, [ended.pk, waiting.pk], 1)]
    assert as_learner.get(ALLOCATIONS).json() == []


def every_range_taken(cloud, make_user):
    allocations.open_allocation(make_user("first"), "w1")
    allocations.open_allocation(make_user("second"), "w2")


def no_room_in_nova(cloud, make_user):
    keep_ready({})
    cloud.missing, cloud.room = {1, 2}, False
    build_failed(1, "slot 1's stack was not created in time")


def four_stacks_with_one_above_a_lowered_max_ranges(cloud, make_user):
    keep_ready({})
    cloud.standing_from_the_start, cloud.slots = False, 5
    opened = [allocations.open_allocation(make_user(f"held{one}"), "w2") for one in range(5)]
    allocations.close_allocation(opened[3])
    slot_build_timers_fired()
    cloud.slots = 4


@pytest.mark.parametrize("full", [every_range_taken, no_room_in_nova, four_stacks_with_one_above_a_lowered_max_ranges])
def test_a_press_with_no_room_for_another_range_is_refused_and_leaves_every_stack_as_it_is(as_learner, cloud,
                                                                                         make_user, full):
    full(cloud, make_user)
    before = Allocation.objects.count(), cloud.standing_stacks(), {number: slot.ensured[:]
                                                                   for number, slot in cloud.held.items()}

    refused(pressed(as_learner, "w1"), 503, "range_quota_full")

    assert (Allocation.objects.count(), cloud.standing_stacks(), {number: slot.ensured
                                                                  for number, slot in cloud.held.items()}) == before


def test_a_press_with_no_ready_range_builds_one_at_once_and_waits_minutes_not_hours_for_its_learner(as_learner,
                                                                                                   on_demand):
    shown = pressed(as_learner, "w2").json()
    ensured_in_the_press = on_demand.in_slot(1).ensured[:]
    built()
    read = as_learner.get(f"{ALLOCATIONS}{shown['allocation']}/").json()
    kept = as_learner.post(f"{ALLOCATIONS}{shown['allocation']}/heartbeat/").json()

    assert (shown["slot"], shown["ready"], ensured_in_the_press) == (1, False, ["w2"])
    assert at(shown["expires_at"]) < timezone.now() + timedelta(minutes=6)
    assert read["ready"] is True and on_demand.in_slot(1).configured == 1
    assert read["objectives"] == [{"key": one.key, "name": one.name} for one in content.read_wargame("w2").objectives]
    assert at(kept["expires_at"]) > timezone.now() + timedelta(minutes=20)


def test_a_press_reads_the_cloud_before_it_takes_the_lock_every_close_waits_on(on_demand, make_user, monkeypatch):
    locked = {}
    for name in ("standing_stacks", "has_room"):
        reading = getattr(type(on_demand), name)
        monkeypatch.setattr(type(on_demand), name, lambda self, name=name, reading=reading: (
            locked.setdefault(name, allocations.choosing.within.locked()), reading(self))[1])

    allocations.open_allocation(make_user("first"), "w1")

    assert locked == {"standing_stacks": False, "has_room": False}


def test_two_presses_at_once_take_one_range_for_one_learner_and_two_for_two(as_learner, cloud, learner, other,
                                                                           monkeypatch):
    keep_ready({})
    cloud.in_slot(2).stood = None
    seeing = sandbox.seen

    def landing_meanwhile(user):
        def seen(*given):
            monkeypatch.setattr(sandbox, "seen", seeing)
            looked = seeing(*given)
            landed.append(allocations.open_allocation(user, "w1"))
            return looked
        monkeypatch.setattr(sandbox, "seen", seen)

    landed = []
    landing_meanwhile(other)
    beside_another = pressed(as_learner, "w1").json()
    allocations.close_allocation(Allocation.objects.get(pk=beside_another["allocation"]))
    built()
    landing_meanwhile(learner)
    beside_itself = pressed(as_learner, "w1")

    assert (landed[0].slot, beside_another["slot"]) == (1, 2)
    assert beside_itself.status_code == 200 and beside_itself.json()["allocation"] == landed[1].pk
    assert Allocation.objects.filter(closed=None).count() == 2


def test_a_press_for_a_wargame_that_never_was_or_was_deleted_meanwhile_opens_nothing(as_learner, cloud, monkeypatch):
    refused(pressed(as_learner, "nowhere"), 400, "unknown_wargame", path="wargame")
    before_the_delete = content.wargame_ids()
    Wargame.objects.filter(pk="w2").update(deleted=timezone.now())
    monkeypatch.setattr(content, "wargame_ids", lambda: before_the_delete)

    refused(pressed(as_learner, "w2"), 400, "unknown_wargame")
    assert not Allocation.objects.exists()


@pytest.mark.parametrize("found_by", ["the learner's read", "the sweep"])
def test_a_range_that_did_not_build_closes_its_allocation_with_the_reason_and_deletes_its_stack(
        as_learner, on_demand, learner, other, found_by):
    standing = allocations.open_allocation(other, "w2")
    built()
    held = allocations.open_allocation(learner, "w1")
    build_failed(held.slot, "the stack was not created and set up in time")

    if found_by == "the sweep":
        assert allocations.expire() == [held.pk]
    read = as_learner.get(f"{ALLOCATIONS}{held.pk}/").json()

    assert read["closed"] is not None and read["closed_reason"] == "range_build_failed"
    assert on_demand.in_slot(held.slot).stood is None and allocations.ready(standing)


def test_a_build_the_cloud_refuses_is_answered_at_the_press_and_leaves_no_allocation_open(as_learner, on_demand):
    on_demand.in_slot(1).fails_to_build = "no active image cr-kali-bake1 in Glance"

    refused(pressed(as_learner, "w1"), 503, "range_drifted")

    [held] = Allocation.objects.all()
    assert held.closed is not None and held.closed_reason == "range_build_failed"


def test_a_press_whose_allocation_is_not_saved_leaves_no_build_behind(on_demand, make_user, monkeypatch):
    def lost(**given):
        raise RuntimeError("server closed the connection unexpectedly")

    with monkeypatch.context() as broken, pytest.raises(RuntimeError):
        broken.setattr(Allocation.objects, "create", lost)
        allocations.open_allocation(make_user("first"), "w1")
    later = sandbox.clock() + slot_builds.START_HOLD + 80
    monkeypatch.setattr(sandbox, "clock", lambda: later)
    due.arm_from_store()
    built()

    assert on_demand.in_slot(1).stood is None and on_demand.in_slot(1).ensured == [] and state(1) == slot_builds.IDLE


def test_a_press_on_a_number_whose_build_failed_never_hands_out_the_stack_left_there(cloud, make_user):
    keep_ready({})
    build_failed(1, "slot 1 was not set up in time: ssh refused")

    held = allocations.open_allocation(make_user("second"), "w1")
    built()

    assert held.slot == 1 and cloud.in_slot(1).resets == 1 and allocations.ready(held)


def test_leaving_a_range_deletes_its_stack_once_and_a_late_second_close_spares_the_next_learner_s(on_demand, make_user):
    first = allocations.open_allocation(make_user("first"), "w1")
    from_another_tab = Allocation.objects.get(pk=first.pk)

    allocations.close_allocation(first)
    slot_build_timers_fired()
    left = on_demand.in_slot(1).stood, on_demand.in_slot(1).configured, state(1)
    second = allocations.open_allocation(make_user("second"), "w1")
    allocations.close_allocation(from_another_tab)
    building = state(1)
    built()

    assert left == (None, 0, slot_builds.IDLE)
    assert second.slot == 1 and building == slot_builds.BUILDING
    assert allocations.ready(second) and not allocations.ready(from_another_tab)


def test_a_number_is_free_again_only_once_heat_has_deleted_its_stack(as_learner, on_demand, make_user):
    first = allocations.open_allocation(make_user("first"), "w1")
    on_demand.in_slot(1).deletes_at_once = False

    allocations.close_allocation(first)
    beside = pressed(as_learner, "w2").json()
    slot_build_timers_fired()
    while_it_deletes = state(1)
    on_demand.in_slot(1).stood = None
    slot_build_timers_fired()

    assert (beside["slot"], while_it_deletes, state(1)) == (2, slot_builds.DELETING, slot_builds.IDLE)
    assert allocations.open_allocation(make_user("third"), "w2").slot == 1


def test_a_press_that_lands_while_a_range_is_returned_takes_another_number(on_demand, make_user, monkeypatch):
    first = allocations.open_allocation(make_user("first"), "w1")
    slot = type(on_demand.in_slot(1))
    deleting, meanwhile = slot.reset_slot, []

    def pressed_meanwhile(returned):
        meanwhile.append((allocations.open_allocation(make_user("second"), "w1"), allocations.ready(first)))
        return deleting(returned)

    monkeypatch.setattr(slot, "reset_slot", pressed_meanwhile)
    allocations.close_allocation(first)
    monkeypatch.setattr(slot, "reset_slot", deleting)
    built()
    [(second, first_ready)] = meanwhile

    assert first_ready is False and second.slot == 2 and allocations.ready(second)
    assert on_demand.in_slot(1).stood is None and state(1) == slot_builds.IDLE


def test_a_press_that_lands_while_the_pool_is_filled_keeps_the_build_it_started(on_demand, make_user, monkeypatch):
    on_demand.slots = 1
    build_failed(1, "slot 1's stack was not created and set up in time")
    reading, meanwhile = type(on_demand).plan_slots, []

    def pressed_meanwhile(cloud, numbers=None):
        if not meanwhile:
            meanwhile.append(allocations.open_allocation(make_user("second"), "w1"))
        return reading(cloud, numbers)

    monkeypatch.setattr(type(on_demand), "plan_slots", pressed_meanwhile)
    allocations.fill_pool()
    built()
    [held] = meanwhile
    held.refresh_from_db()

    assert held.closed is None and allocations.ready(held) and on_demand.in_slot(1).stood == "w1"


def closed_by_a_process_that_died(make_user, monkeypatch) -> tuple:
    held = allocations.open_allocation(make_user("first"), "w1")
    built()
    unfinished = []
    with monkeypatch.context() as died:
        died.setattr(allocations, "finish_closing", lambda *given: unfinished.append(given))
        allocations.close_allocation(held)
    return unfinished[0]


def test_a_close_its_process_left_is_finished_at_startup_once_its_hold_has_run_out(on_demand, make_user, monkeypatch):
    closed_by_a_process_that_died(make_user, monkeypatch)
    keep_ready({"w1": 2})
    deadline = slot_builds.standing(sandbox.store(), 1).deadline
    deadlines.timers.clear()

    due.arm_from_store()
    deadlines.timers.run_due()
    within_the_hold = state(1), on_demand.in_slot(1).resets, deadlines.timers.armed_at(deadlines.close_hold(1))
    later = deadline + 1
    monkeypatch.setattr(sandbox, "clock", lambda: later)
    monkeypatch.setattr(deadlines.timers, "now", lambda: later)
    deadlines.timers.run_due()
    built()

    assert within_the_hold == (slot_builds.REFILLING, 0, deadline)
    assert on_demand.in_slot(1).resets == 1 and (on_demand.in_slot(1).stood, state(1)) == ("w1", slot_builds.IDLE)


def test_a_slow_close_that_was_taken_over_leaves_the_next_learner_s_stack_standing(on_demand, make_user, monkeypatch):
    slow = closed_by_a_process_that_died(make_user, monkeypatch)
    later = slot_builds.standing(sandbox.store(), 1).deadline + 1
    monkeypatch.setattr(sandbox, "clock", lambda: later)
    allocations.fill_pool()
    slot_build_timers_fired()
    second = allocations.open_allocation(make_user("second"), "w1")
    built()

    allocations.finish_closing(*slow)

    assert second.slot == 1 and allocations.ready(second) and on_demand.in_slot(1).resets == 1


def test_a_build_that_fails_after_its_range_was_left_keeps_the_delete_the_close_owes(on_demand, make_user, monkeypatch):
    slot = on_demand.in_slot(1)
    slot.deletes_at_once = False
    building = type(slot).ensure_slot

    def left_then_unanswered(self, renew=True, wargame=""):
        building(self, renew, wargame)
        allocations.close_allocation(Allocation.objects.get(slot=1, closed=None))
        raise RangeUnavailable("the read after the create timed out")

    with monkeypatch.context() as slow:
        slow.setattr(type(slot), "ensure_slot", left_then_unanswered)
        with pytest.raises(sandbox.errors.Unavailable):
            allocations.open_allocation(make_user("first"), "w1")
    owed = state(1)
    slot.deletes_at_once = True
    slot_build_timers_fired()

    assert owed == slot_builds.DELETING and slot.stood is None and state(1) == slot_builds.IDLE


def test_a_delete_heat_did_not_answer_stays_owed_and_is_asked_again_after_its_retry_time(on_demand, make_user,
                                                                                        monkeypatch):
    held = allocations.open_allocation(make_user("first"), "w1")
    built()
    slot = on_demand.in_slot(1)

    def unanswered(self):
        raise RangeUnavailable("could not reach heat: read timed out")

    with monkeypatch.context() as heat_down:
        heat_down.setattr(type(slot), "teardown_slot", unanswered)
        allocations.close_allocation(held)
        slot_build_timers_fired()
    deadlines.advance_slot_build(1)
    before_the_retry = state(1), slot.stood, deadlines.timers.armed_at(deadlines.slot_build_timer(1)) is not None
    later = sandbox.clock() + slot_builds.DELETE_RETRY_FIRST + 1
    monkeypatch.setattr(sandbox, "clock", lambda: later)
    deadlines.advance_slot_build(1)

    assert before_the_retry == (slot_builds.DELETING, "w1", True)
    assert (state(1), slot.stood) == (slot_builds.IDLE, None)


@pytest.fixture
def behind(monkeypatch, settings):
    settings.READ_IN_BACKGROUND = True
    started = []

    class HeldThread:
        def __init__(self, target, args, daemon, **named):
            self.target, self.args = target, args

        def start(self):
            started.append(self)

    monkeypatch.setattr(allocations.threading, "Thread", HeldThread)

    def finished() -> None:
        [held] = [one for one in started if one.target is allocations.finish_closing_behind]
        allocation_id, *rest = held.args
        allocations.finish_closing(Allocation.objects.get(pk=allocation_id), *rest)

    return finished


def test_returning_a_range_answers_at_once_and_resets_the_slot_after_the_last_read_and_the_running_rule_test(
        as_learner, cloud, allocation, learner, other, behind, monkeypatch):
    found = lifecycle.start_round(pvp(allocation, other, learner))
    slot, order = cloud.in_slot(allocation.slot), []
    resetting = slot.reset_slot
    monkeypatch.setattr(lifecycle, "end_reads", lambda one, wait=False: order.append(("read", one.pk)))
    monkeypatch.setattr(ruletest, "wait_until_free", lambda held, engine: order.append(("rule test", held, engine)))
    monkeypatch.setattr(slot, "reset_slot", lambda: order.append("reset") or resetting())

    answer = as_learner.post(f"{ALLOCATIONS}{allocation.pk}/close/")
    found.refresh_from_db()
    before = order[:], slot_builds.held_while_closing(sandbox.store(), allocation.slot)
    behind()
    rebuilding = state(allocation.slot)
    built()

    assert answer.status_code == 200 and answer.json()["closed"] is not None
    assert (found.phase, found.end_reason) == ("ended", "ended_by_operator") and before == ([], True)
    assert order == [("read", found.pk), ("rule test", allocation.pk, "waf"), "reset"]
    assert rebuilding == slot_builds.BUILDING and slot.stood == "w1" and state(allocation.slot) == slot_builds.IDLE


def by_a_press(client, held):
    refused(pressed(client, "w1"), 503, "range_not_free_yet")


def by_its_heartbeat(client, held):
    refused(client.post(f"{ALLOCATIONS}{held.pk}/heartbeat/"), 409, "allocation_closed")


def by_a_staff_try(client, held):
    assert trials.still_open(Allocation.objects.get(pk=held.pk)) is False


@pytest.mark.waits_for_the_range_s_logs
@pytest.mark.parametrize("closed_by", [by_a_press, by_its_heartbeat, by_a_staff_try])
def test_an_expired_range_closes_on_the_next_request_which_never_waits_for_its_round_s_late_logs(
        as_learner, cloud, allocation, learner, other, make_user, settings, monkeypatch, behind, closed_by):
    allocations.open_allocation(make_user("holder"), "w2")
    settings.READ_IN_BACKGROUND = False
    found = lifecycle.start_round(pvp(allocation, other, learner))
    settings.READ_IN_BACKGROUND, settings.LOGS_WAIT_SECONDS = True, 300
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    paused, caught_up = [], [False]
    monkeypatch.setattr(command_log, "relayed_since", lambda slot, since: caught_up[0])
    monkeypatch.setattr(lifecycle, "pause_for_logs", lambda: (paused.append(True), caught_up.insert(0, True)))

    closed_by(as_learner, allocation)
    allocation.refresh_from_db()
    found.refresh_from_db()
    waited_on_the_request = paused[:]
    held = slot_builds.held_while_closing(sandbox.store(), allocation.slot)
    behind()

    assert allocation.closed is not None and found.end_reason == "allocation_expired"
    assert (waited_on_the_request, held, paused) == ([], True, [True])
    assert state(allocation.slot) == slot_builds.BUILDING


def test_a_heartbeat_moves_the_expiry_later_and_never_earlier(as_learner, allocation):
    soon, late = timezone.now() + timedelta(minutes=1), timezone.now() + timedelta(hours=2)
    beat = f"{ALLOCATIONS}{allocation.pk}/heartbeat/"

    Allocation.objects.filter(pk=allocation.pk).update(expires_at=soon)
    moved = at(as_learner.post(beat).json()["expires_at"])
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=late)
    kept = at(as_learner.post(beat).json()["expires_at"])

    assert moved > timezone.now() + timedelta(minutes=20) and kept == late


def test_a_seated_player_keeps_the_range_open_while_the_round_lasts_and_runs_nothing_of_it(browser, allocation, learner,
                                                                                          other):
    found = pvp(allocation, other, learner)
    beat = f"{ALLOCATIONS}{allocation.pk}/heartbeat/"
    browser.force_authenticate(learner)
    by_opener = browser.get(url(found)).json()
    browser.force_authenticate(other)
    by_other = browser.get(url(found)).json()

    assert [(read["operated"], read["opened_by"]) for read in (by_opener, by_other)] == [
        (True, learner.username), (False, learner.username)]
    assert browser.post(beat).status_code == 200
    for path in (f"{ALLOCATIONS}{allocation.pk}/close/", url(found, "start/"), url(found, "end/"), url(found, "discard/")):
        refused(browser.post(path), 403, "not_operator")
    lifecycle.end_round(found, "ended_by_operator")
    refused(browser.post(beat), 403, "not_a_player")


def test_a_learner_in_a_wargame_that_is_no_longer_listed_still_reads_its_name_and_its_text(as_learner, allocation,
                                                                                           other, learner):
    found = pvp(allocation, other, learner)
    held = as_learner.get("/api/allocations/").json() + as_learner.get("/api/rounds/", {"mine": "true"}).json()
    detail = as_learner.get(f"{ALLOCATIONS}{allocation.pk}/").json()
    own = {"name": allocation.wargame.name, "lead": allocation.wargame.lead, "about": allocation.wargame.about,
           "host": "w1.range.fsl.aps.or.kr", "customers": True}

    assert as_learner.get("/api/wargames/").json() == [] and own["name"] and own["about"]
    assert [one["wargame_name"] for one in [*held, *detail["rounds"]]] == [own["name"]] * 3
    assert detail["wargame_shown"] == as_learner.get(url(found)).json()["wargame_shown"] == own


def test_a_range_just_returned_is_told_apart_from_ranges_that_are_all_held(as_learner, cloud, allocation, make_user,
                                                                           behind, settings):
    settings.READ_IN_BACKGROUND = True
    for number in range(cloud.slots - 1):
        allocations.open_allocation(make_user(f"holder{number}"), "w1")

    refused(pressed(as_learner, "w2"), 409, "range_held")
    as_learner.post(f"{ALLOCATIONS}{allocation.pk}/close/")
    waiting = refused(pressed(as_learner, "w2"), 503, "range_not_free_yet")
    behind()
    slot_build_timers_fired()
    opened = pressed(as_learner, "w2").json()

    assert waiting["params"]["retry_after"] <= 30 and opened["slot"] == allocation.slot
