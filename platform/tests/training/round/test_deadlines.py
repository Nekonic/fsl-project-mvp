import threading
import time
from datetime import timedelta

import pytest
import requests
from django.conf import settings
from django.utils import timezone
from rest_framework.test import APIClient

from sandbox import attacker, slot_builds
from telemetry.models import Detection, Event
from testing.fakes import W1_TRUTH, FakeElastic
from tests.shape import refused
from tests.training.round.conftest import bot_round, pvp, url, keep_ready
from training.models import Allocation, BotRun, Round, RoundRecord
from training.defence import rules as defence_rules
from training.round import allocation as allocations
from training.round import bot_runs
from training.round import deadlines
from training.round import due
from training.round import lifecycle as service
from training.traffic import customers

KEY = "launcher-placeholder-key"


def at(monkeypatch, when):
    monkeypatch.setattr(deadlines.timers, "now", lambda: when.timestamp())


def judged_after(found):
    return found.ended + timedelta(seconds=settings.JUDGE_AFTER_SECONDS)


@pytest.fixture
def running(allocation, learner, other):
    return service.start_round(pvp(allocation, other, learner))


def test_a_started_round_ends_at_its_limit_with_no_request(monkeypatch, running):
    assert running.ends_at is not None
    assert deadlines.timers.armed_at(deadlines.round_end(running.pk)) == running.ends_at.timestamp()

    at(monkeypatch, running.ends_at - timedelta(seconds=1))
    deadlines.timers.run_due()
    running.refresh_from_db()
    assert running.phase == service.RUNNING

    at(monkeypatch, running.ends_at + timedelta(seconds=1))
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert (running.phase, running.end_reason) == (service.ENDED, "time_limit")
    assert running.ending_since is None and running.read_at is not None, "the end reads ran on the timer"
    assert deadlines.timers.armed_at(deadlines.judge(running.pk)) == judged_after(running).timestamp()


def test_startup_rearms_every_owed_timer_and_ends_a_round_past_its_limit(running, make_user):
    late = timedelta(seconds=901)
    Round.objects.filter(pk=running.pk).update(started=running.started - late, ends_at=running.ends_at - late)
    ended = service.start_round(pvp(allocations.open_allocation(make_user("second"), "w2"), make_user("third"),
                                    make_user("fourth")))
    service.end_round(ended, "ended_by_operator")
    deadlines.timers.clear()

    due.arm_from_store()

    assert deadlines.timers.armed_at(deadlines.expiry(running.allocation_id)) is not None
    assert deadlines.timers.armed_at(deadlines.judge(ended.pk)) is not None
    deadlines.timers.run_due()
    running.refresh_from_db()
    assert (running.phase, running.end_reason) == (service.ENDED, "time_limit")
    assert running.ended <= running.ends_at


def test_a_judge_cut_short_by_a_restart_is_still_judged(monkeypatch, running):
    service.end_round(running, "ended_by_operator")
    now = timezone.now()
    Round.objects.filter(pk=running.pk).update(ended=now - timedelta(seconds=settings.JUDGE_AFTER_SECONDS + 60),
                                               reading_since=now - timedelta(seconds=30), judged_at=None)
    deadlines.timers.clear()

    due.arm_from_store()
    deadlines.timers.run_due()
    later = timezone.now() + service.READ_ABANDONED
    at(monkeypatch, later)
    monkeypatch.setattr(service.timezone, "now", lambda: later)
    deadlines.timers.run_due()

    running.refresh_from_db()
    assert running.judged_at is not None, (
        f"the old process began judging at {running.reading_since} and died; judge timers armed: "
        f"{[key for key in deadlines.timers.keys() if key[0] == 'judge']}")


def test_a_round_whose_ender_died_before_it_said_why_still_ends_at_its_limit(monkeypatch, running):
    Round.objects.filter(pk=running.pk).update(ending_since=timezone.now() - timedelta(minutes=10))
    deadlines.timers.clear()

    due.arm_from_store()

    running.refresh_from_db()
    assert running.phase == service.RUNNING
    assert deadlines.timers.armed_at(deadlines.round_end(running.pk)) == running.ends_at.timestamp(), (
        f"round {running.pk} runs until {running.ends_at} and nothing ends it: armed "
        f"{[key for key in deadlines.timers.keys() if key[1] == running.pk]}")
    assert deadlines.timers.armed_at(deadlines.benign_pass(running.pk)) is not None

    at(monkeypatch, running.ends_at + timedelta(seconds=1))
    deadlines.timers.run_due()
    running.refresh_from_db()
    assert (running.phase, running.end_reason) == (service.ENDED, "time_limit")


def test_a_round_whose_ender_is_still_within_its_wait_is_taken_over_and_then_ends_at_its_limit(monkeypatch,
                                                                                              running):
    marked = timezone.now() - timedelta(minutes=1)
    Round.objects.filter(pk=running.pk).update(ending_since=marked)
    deadlines.timers.clear()

    due.arm_from_store()
    assert deadlines.timers.armed_at(deadlines.round_end(running.pk)) == (marked + service.END_ABANDONED).timestamp()

    at(monkeypatch, marked + service.END_ABANDONED + timedelta(seconds=1))
    monkeypatch.setattr(service.timezone, "now", lambda: marked + service.END_ABANDONED + timedelta(seconds=1))
    deadlines.timers.run_due()

    running.refresh_from_db()
    assert running.phase == service.RUNNING
    assert deadlines.timers.armed_at(deadlines.round_end(running.pk)) == running.ends_at.timestamp(), (
        "an ender that left no reason is waited out, then the round keeps its time limit")


def test_a_limit_reached_while_another_ender_holds_the_round_is_taken_over_when_that_ender_never_finishes(
        monkeypatch, running):
    marked = running.ends_at - timedelta(seconds=30)
    Round.objects.filter(pk=running.pk).update(ending_since=marked)
    at(monkeypatch, running.ends_at + timedelta(seconds=1))
    monkeypatch.setattr(service.timezone, "now", lambda: running.ends_at + timedelta(seconds=1))
    deadlines.timers.run_due()
    running.refresh_from_db()
    assert running.phase == service.RUNNING
    assert deadlines.timers.armed_at(deadlines.round_end(running.pk)) == (marked + service.END_ABANDONED).timestamp()

    after = marked + service.END_ABANDONED + timedelta(seconds=1)
    at(monkeypatch, after)
    monkeypatch.setattr(service.timezone, "now", lambda: after)
    deadlines.timers.run_due()

    running.refresh_from_db()
    assert (running.phase, running.end_reason) == (service.ENDED, "time_limit")


def test_an_attack_write_after_ends_at_is_refused_round_closed(as_learner, allocation, learner, other):
    found = service.start_round(pvp(allocation, learner, other))
    Round.objects.filter(pk=found.pk).update(ends_at=timezone.now() - timedelta(seconds=1))

    refused(as_learner.post(url(found, "attack/origins/next/")), 409, "round_closed")
    refused(as_learner.post(url(found, "attack/requests/"), {"method": "GET", "path": "/"}, format="json"), 409,
            "round_closed")
    assert Round.objects.get(pk=found.pk).phase == service.RUNNING, "the refusal ends nothing; the timer does"


@pytest.mark.parametrize("how", ["forfeit", "loot"])
def test_a_forfeit_and_a_last_loot_are_read_and_judged_with_no_request(monkeypatch, browser, running, learner,
                                                                         other, how):
    if how == "forfeit":
        browser.force_authenticate(learner)
        assert browser.post(url(running, "defence/forfeit/")).status_code == 200
    else:
        browser.force_authenticate(other)
        loot = {"value": [{"username": name, "hash": value} for name, value in W1_TRUTH.items()]}
        assert browser.post(url(running, "attack/loot/"), loot, format="json").json()["lost"] is True
    browser.logout()
    running.refresh_from_db()
    assert running.phase == service.ENDED and running.ending_since is None and running.read_at is not None
    assert running.judged_at is None

    at(monkeypatch, judged_after(running))
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.end_reason == ("forfeit_defence" if how == "forfeit" else "all_objectives_lost")
    assert running.judged_at is not None
    assert RoundRecord.objects.filter(round_number=running.pk).exists()


def test_the_first_benign_pass_fires_at_running(running):
    assert customers.benign_cases(running)
    armed = deadlines.timers.armed_at(deadlines.benign_pass(running.pk))
    assert armed is not None and armed <= timezone.now().timestamp()
    assert customers.passes(running) == 0

    deadlines.timers.run_due()

    assert customers.passes(running) == 1
    following = deadlines.timers.armed_at(deadlines.benign_pass(running.pk))
    assert following is not None and following >= timezone.now().timestamp() + customers.BENIGN_EVERY_S - 5


def test_a_benign_pass_that_sent_nothing_is_armed_again_after_its_interval_not_at_once(monkeypatch, running):
    def unreachable(found):
        raise OSError("the customers' box did not answer")

    monkeypatch.setattr(customers, "fire_pass", unreachable)

    deadlines.timers.run_due()

    following = deadlines.timers.armed_at(deadlines.benign_pass(running.pk))
    assert customers.passes(running) == 0
    assert following is not None and following >= timezone.now().timestamp() + customers.BENIGN_EVERY_S - 5, (
        "a pass that recorded nothing was armed at once again and fired in a loop")


def test_an_expiry_timer_respects_kept_open_and_a_moved_expiry(monkeypatch, allocation):
    first = allocation.expires_at
    assert deadlines.timers.armed_at(deadlines.expiry(allocation.pk)) == first.timestamp()
    moved = first + timedelta(minutes=10)
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=moved)

    at(monkeypatch, first + timedelta(seconds=1))
    deadlines.timers.run_due()
    assert Allocation.objects.get(pk=allocation.pk).closed is None
    assert deadlines.timers.armed_at(deadlines.expiry(allocation.pk)) == moved.timestamp()

    at(monkeypatch, moved + timedelta(seconds=1))
    with allocations.keeping_open(allocation):
        deadlines.timers.run_due()
        assert Allocation.objects.get(pk=allocation.pk).closed is None
    deadlines.timers.run_due()

    closed = Allocation.objects.get(pk=allocation.pk)
    assert closed.closed is not None and closed.closed_reason == "allocation_expired"


def test_every_closed_allocation_shares_one_retention_timer_armed_for_the_earliest_and_armed_again_after_a_prune(
        monkeypatch, allocation, make_user):
    later = allocations.open_allocation(make_user("second"), "w2")
    allocations.close_allocation(allocation, "ended_by_operator")
    allocations.close_allocation(later, "ended_by_operator")
    first = Allocation.objects.get(pk=allocation.pk).closed
    Allocation.objects.filter(pk=later.pk).update(closed=first + timedelta(minutes=30))

    assert [key for key in deadlines.timers.keys() if key[0] == "retention"] == [deadlines.RETENTION], (
        "a timer per closed allocation fired every prune at once after a restart")
    assert deadlines.timers.armed_at(deadlines.RETENTION) == (first + deadlines.retained_for()).timestamp()

    at(monkeypatch, first + deadlines.retained_for() + timedelta(seconds=1))
    deadlines.timers.run_due()

    assert not Allocation.objects.filter(pk=allocation.pk).exists()
    assert Allocation.objects.filter(pk=later.pk).exists()
    assert deadlines.timers.armed_at(deadlines.RETENTION) == (
        first + timedelta(minutes=30) + deadlines.retained_for()).timestamp()


def test_the_judge_keeps_the_round_record_and_a_bot_run_s_last_report_keeps_it_after(
        monkeypatch, settings, forget_counts, as_learner, allocation, bot_problem, learner):
    settings.BOT_LAUNCHER_KEY = KEY
    launcher = APIClient(REMOTE_ADDR="203.0.113.8")
    found = Round.objects.get(pk=bot_round(as_learner, allocation, bot_problem, learner, {"step": "1"}).json()["round"])
    found = service.start_round(found)
    claimed = launcher.post("/api/bot-runs/claim/", {"launcher": {"claude_code": "2.1.284"}}, format="json",
                            HTTP_AUTHORIZATION=f"Bearer {KEY}").json()
    service.end_round(found, "ended_by_operator")
    found.refresh_from_db()

    at(monkeypatch, judged_after(found))
    deadlines.timers.run_due()
    found.refresh_from_db()
    kept = RoundRecord.objects.get(round_number=found.pk)
    assert found.judged_at is not None and kept.bot["attack"]["cost_usd"] is None

    launcher.post(f"/api/bot-runs/{claimed['run']}/finish/", {"exit": "forfeit_attack", "turns": 64,
                                                             "cost_usd": 1.07, "refusals": 0},
                  format="json", HTTP_AUTHORIZATION=f"Bearer {KEY}")

    assert BotRun.objects.get(pk=claimed["run"]).cost_usd == 1.07
    assert RoundRecord.objects.get(round_number=found.pk).bot["attack"]["cost_usd"] == 1.07


@pytest.mark.parametrize("closing_came", [False, True])
def test_a_bot_run_whose_closing_never_came_tells_the_round_when_its_wait_runs_out(
        monkeypatch, settings, forget_counts, as_learner, allocation, bot_problem, learner, closing_came):
    settings.BOT_LAUNCHER_KEY = KEY
    launcher = APIClient(REMOTE_ADDR="203.0.113.8")
    found = Round.objects.get(pk=bot_round(as_learner, allocation, bot_problem, learner, {"step": "1"}).json()["round"])
    found = service.start_round(found)
    claimed = launcher.post("/api/bot-runs/claim/", {"launcher": {"claude_code": "2.1.284"}}, format="json",
                            HTTP_AUTHORIZATION=f"Bearer {KEY}").json()
    service.end_round(found, "ended_by_operator")
    if closing_came:
        launcher.post(f"/api/bot-runs/{claimed['run']}/finish/", {"exit": "ended_by_operator", "turns": 12,
                                                                 "cost_usd": 0.4, "refusals": 0},
                      format="json", HTTP_AUTHORIZATION=f"Bearer {KEY}")
    run = BotRun.objects.get(pk=claimed["run"])
    due = run.finished + bot_runs.CLOSING_WAIT

    def told():
        return list(Event.objects.filter(round_id=found.pk, kind="player.bot_run").order_by("id")
                    .values_list("body", flat=True))

    before = told()
    assert deadlines.timers.armed_at(deadlines.bot_closing(run.pk)) == due.timestamp()
    at(monkeypatch, due - timedelta(seconds=1))
    deadlines.timers.run_due()
    early = told()
    at(monkeypatch, due)
    deadlines.timers.run_due()

    assert early == before
    assert told() == before + ([] if closing_came else [{"side": "attack", "status": "finished"}])


def test_a_slot_s_build_is_followed_until_it_settles_and_a_delete_heat_keeps_running_backs_off(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(deadlines.timers, "now", lambda: clock[0])

    def armed(held):
        deadlines.followed(held)
        return deadlines.timers.armed_at(deadlines.slot_build_timer(3))

    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.STARTING, deadline=1120.0)) == 1120.0
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.BUILDING, deadline=2800.0)) == 1000.0 + deadlines.BUILD_FOLLOW_SECONDS, (
        "Heat tells nothing, so a stack it has not yet stood is looked at again shortly")
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.BUILDING, deadline=1002.0)) == 1002.0
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.BUILDING, deadline=2800.0, stood=True)) == 2800.0, (
        "once the stack stands, the boxes' ready notices advance the build and nothing polls them")
    for role in deadlines.READY_ROLES:
        deadlines.slot_said_ready(3, role)
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.BUILDING, deadline=2800.0, stood=True)) == (
        1000.0 + deadlines.TARGET_POLL_SECONDS), (
        "the target sends no ready notice, so once the other boxes said ready a wait on it that ran out is "
        "held again a second later")
    assert deadlines.TARGET_POLL_SECONDS <= 1.0
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.BUILDING, deadline=1000.5, stood=True)) == 1000.5
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.CONFIGURING, deadline=2800.0, stood=True)) == (
        1000.0 + deadlines.READY_RETRY_SECONDS)
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.DELETING, deadline=995.0)) == 1000.0 + deadlines.GONE_POLL_SECONDS
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.DELETING, deadline=1001.0)) == 1001.0
    clock[0] += deadlines.GONE_WAIT_SECONDS
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.DELETING, deadline=995.0)) == clock[0] + slot_builds.DELETE_RETRY_FIRST, (
        "a delete Heat kept running past the wait was polled every few seconds for good")
    assert armed(slot_builds.SlotBuild(slot=3, state=slot_builds.DELETING, deadline=clock[0] + 240)) == clock[0] + 240
    assert armed(slot_builds.SlotBuild(slot=3)) is None and 3 not in deadlines.deleting_since


def test_a_slot_s_step_holds_a_wait_on_the_target_only_once_kali_the_waf_and_the_infra_said_ready(monkeypatch):
    waits = []

    def advance(number, wait=0.0):
        waits.append(wait)
        return slot_builds.SlotBuild(slot=number, state=slot_builds.BUILDING, deadline=9e9, stood=True)

    monkeypatch.setattr(deadlines.sandbox, "advance_slot", advance)
    monkeypatch.setattr(deadlines, "followed", lambda done: None)
    *first, last = sorted(deadlines.READY_ROLES)
    due.stepped(3)
    for role in first:
        deadlines.slot_said_ready(3, role)
    due.stepped(3)
    deadlines.slot_said_ready(3, last)
    due.stepped(3)

    assert waits == [0.0, 0.0, deadlines.TARGET_WAIT_SECONDS], (
        "the target sends no ready notice; once the others said ready the step waits on its ready file")
    assert 0 < deadlines.TARGET_WAIT_SECONDS <= 30, (
        "a close's delete is followed only after the step's wait ends, and a deleted target answers nothing")


def test_a_slot_s_build_takes_one_step_at_a_time_and_a_call_during_a_step_runs_once_after_it(monkeypatch, settings):
    settings.READ_IN_BACKGROUND = True
    entered, release, held = threading.Event(), threading.Event(), threading.Lock()
    inside, most, calls = [0], [0], []

    def advance(number, wait=0.0):
        with held:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
            calls.append(number)
            first = len(calls) == 1
        if first:
            entered.set()
            release.wait(5)
        with held:
            inside[0] -= 1
        return slot_builds.SlotBuild(slot=number, state=slot_builds.BUILDING, deadline=9e9, stood=True)

    monkeypatch.setattr(deadlines.sandbox, "advance_slot", advance)
    monkeypatch.setattr(deadlines, "followed", lambda done: None)
    stepping = threading.Thread(target=deadlines.advance_slot_build, args=(3,))
    stepping.start()
    assert entered.wait(5)
    deadlines.advance_slot_build(3)
    deadlines.advance_slot_build(3)
    deadlines.advance_slot_build(4)
    assert calls == [3, 4], "a second timer or notice for a slot whose step is running waits for that step"
    assert [thread.name for thread in threading.enumerate() if thread.name.startswith("slot-build")] == [], (
        "the step runs on the thread of the timer or notice that asked for it")
    release.set()
    stepping.join(5)
    assert calls == [3, 4, 3] and most[0] == 2, (
        "the calls that came during the step run once after it, and another slot's step is not held back")


def test_a_follow_that_lands_during_a_step_leaves_one_chain_with_its_gap_between_steps(monkeypatch):
    import time

    from cr import clock

    timers = clock.Timers()
    monkeypatch.setattr(deadlines, "timers", timers)
    monkeypatch.setattr(deadlines, "TARGET_POLL_SECONDS", 0.1)
    monkeypatch.setattr(deadlines, "fill_soon", lambda: None)
    for role in deadlines.READY_ROLES:
        deadlines.slot_said_ready(5, role)
    held, inside, most, starts = threading.Lock(), [0], [0], []
    stop = time.time() + 2.0

    def building():
        return slot_builds.SlotBuild(slot=5, state=slot_builds.BUILDING, deadline=time.time() + 60, stood=True)

    def advance(number, wait=0.0):
        with held:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
            starts.append(time.time())
        time.sleep(0.3)
        with held:
            inside[0] -= 1
        return building() if time.time() < stop else slot_builds.SlotBuild(slot=number)

    monkeypatch.setattr(deadlines.sandbox, "advance_slot", advance)
    timers.start()
    timers.arm(deadlines.slot_build_timer(5), time.time(), lambda: deadlines.advance_slot_build(5))
    time.sleep(0.1)
    deadlines.followed(building())
    time.sleep(2.8)
    timers.clear()
    gaps = [later - earlier for earlier, later in zip(starts, starts[1:])]
    assert most[0] == 1, "a follow during a step started a second chain on the same slot"
    assert sum(gap < 0.35 for gap in gaps) <= 1, (
        f"after one follow during a step the steps ran back to back with no look gap: {[round(gap, 2) for gap in gaps]}")


def test_a_press_follows_its_build_on_the_slot_s_timer_until_the_range_is_ready(as_learner, cloud):
    keep_ready({})
    cloud.standing_from_the_start = False

    shown = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json").json()

    assert slot_builds.standing(deadlines.sandbox.store(), shown["slot"]).state == slot_builds.BUILDING
    assert deadlines.timers.armed_at(deadlines.slot_build_timer(shown["slot"])) is not None
    deadlines.advance_slot_build(shown["slot"])
    assert as_learner.get(f"/api/allocations/{shown['allocation']}/").json()["ready"] is True
    assert deadlines.timers.armed_at(deadlines.slot_build_timer(shown["slot"])) is None


def heartbeat(when) -> dict:
    return {"@timestamp": when.isoformat(), "event": {"module": "kali_audit"},
            "audit": {"record": 'type=SYSCALL msg=audit(1.0:1): key="heartbeat"'}}


@pytest.fixture
def relayed(request, monkeypatch, settings):
    assert request.node.get_closest_marker("waits_for_the_range_s_logs"), (
        "a test that relays the range's logs is marked waits_for_the_range_s_logs, or the judge never asks for them")
    settings.LOGS_WAIT_SECONDS = 300
    held = FakeElastic()
    monkeypatch.setattr("telemetry.elastic.requests.post", held.post)
    return held


def judged_body(found):
    return Event.objects.filter(round_id=found.pk, kind="round.judged").values_list("body", flat=True).first()


@pytest.mark.waits_for_the_range_s_logs
def test_the_judge_waits_while_the_range_s_logs_are_behind_the_end_and_judges_once_they_reach_it(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    relayed.add("before-the-end", heartbeat(running.ended - timedelta(seconds=20)))

    at(monkeypatch, judged_after(running))
    deadlines.timers.run_due()
    running.refresh_from_db()
    assert running.judged_at is None, "the range's last line shipped before the round ended"
    assert deadlines.timers.armed_at(deadlines.judge(running.pk)) == (
        judged_after(running) + service.LOGS_POLL).timestamp()

    relayed.add("after-the-end", heartbeat(running.ended + timedelta(seconds=10)))
    at(monkeypatch, judged_after(running) + timedelta(seconds=90))
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is not None
    assert judged_body(running) == {"logs_caught_up": True, "versions_replayed": True}


@pytest.mark.waits_for_the_range_s_logs
def test_the_judge_judges_anyway_at_the_cap_and_records_that_the_range_s_logs_never_reached_the_end(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    cap = judged_after(running) + service.logs_waited()

    for when in (judged_after(running), cap - timedelta(seconds=1)):
        at(monkeypatch, when)
        deadlines.timers.run_due()
        running.refresh_from_db()
        assert running.judged_at is None
    at(monkeypatch, cap + service.LOGS_POLL)
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is not None
    assert judged_body(running) == {"logs_caught_up": False, "versions_replayed": True}


def test_the_judge_timer_asks_again_while_a_replay_raised_and_judges_at_the_logs_cap_saying_so(
        monkeypatch, settings, running):
    settings.LOGS_WAIT_SECONDS = 300
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()

    def scratch_gone(*given, **named):
        raise RuntimeError("the scratch instance did not answer")

    monkeypatch.setattr(defence_rules, "replay_waf_versions", scratch_gone)
    at(monkeypatch, judged_after(running))
    deadlines.timers.run_due()
    running.refresh_from_db()
    assert running.judged_at is None
    assert deadlines.timers.armed_at(deadlines.judge(running.pk)) == (
        judged_after(running) + service.LOGS_POLL).timestamp(), (
        "user-orders #242 6e: the judge returned on a failed replay and no timer was left to judge the round")

    at(monkeypatch, judged_after(running) + service.logs_waited())
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is not None
    assert judged_body(running) == {"logs_caught_up": True, "versions_replayed": False}


@pytest.mark.waits_for_the_range_s_logs
def test_the_judge_waits_while_elasticsearch_cannot_be_asked(monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()

    def unreachable(*given, **named):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr("telemetry.elastic.requests.post", unreachable)
    at(monkeypatch, judged_after(running))
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is None
    assert deadlines.timers.armed_at(deadlines.judge(running.pk)) == (
        judged_after(running) + service.LOGS_POLL).timestamp()


def unanswered(*given, **named):
    raise requests.ConnectionError("refused")


def ids_alert(when):
    stamp = when.isoformat()
    return {"@timestamp": stamp, "timestamp": stamp, "event": {"module": "suricata"}, "event_type": "alert",
            "src_ip": "198.51.100.9", "alert": {"signature_id": 1001, "signature": "SQL injection in search"},
            "http": {"url": "/search/?q=x", "request_headers": [{"name": "X-Request-ID", "value": "queued"}]}}


def kept_alerts(found):
    return sorted(Detection.objects.filter(round=found).values_list("detection_id", flat=True))


def queued_lines_arrive(relayed, found):
    relayed.add("queued-alert", ids_alert(found.ended - timedelta(seconds=5)))
    relayed.add("after-the-end", heartbeat(found.ended + timedelta(seconds=10)))


@pytest.mark.waits_for_the_range_s_logs
def test_the_judge_gives_the_range_s_logs_their_whole_wait_once_elasticsearch_answers_again(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    outage_ends = judged_after(running) + service.logs_waited() + timedelta(seconds=30)
    monkeypatch.setattr("telemetry.elastic.requests.post", unanswered)
    for when in (judged_after(running), outage_ends):
        at(monkeypatch, when)
        deadlines.timers.run_due()
    monkeypatch.setattr("telemetry.elastic.requests.post", relayed.post)
    at(monkeypatch, outage_ends + service.LOGS_POLL)
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is None, (
        "the judge judged on Elasticsearch's first answer after an outage longer than the logs' wait, before the "
        "lines the range queued during it arrived, so their alerts were never read")

    queued_lines_arrive(relayed, running)
    at(monkeypatch, outage_ends + timedelta(seconds=60))
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is not None
    assert judged_body(running) == {"logs_caught_up": True, "versions_replayed": True}
    assert kept_alerts(running) == ["queued-alert"]


@pytest.mark.waits_for_the_range_s_logs
def test_the_judge_judges_anyway_a_whole_logs_wait_after_elasticsearch_last_did_not_answer(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    outage_ends = judged_after(running) + service.logs_waited() + timedelta(seconds=30)
    monkeypatch.setattr("telemetry.elastic.requests.post", unanswered)
    at(monkeypatch, outage_ends)
    deadlines.timers.run_due()
    monkeypatch.setattr("telemetry.elastic.requests.post", relayed.post)

    for when in (outage_ends + service.LOGS_POLL, outage_ends + service.logs_waited() - timedelta(seconds=1)):
        at(monkeypatch, when)
        deadlines.timers.run_due()
        running.refresh_from_db()
        assert running.judged_at is None
    at(monkeypatch, outage_ends + service.logs_waited() + service.LOGS_POLL)
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is not None
    assert judged_body(running) == {"logs_caught_up": False, "versions_replayed": True}


@pytest.mark.waits_for_the_range_s_logs
def test_a_judge_due_when_the_platform_starts_gives_the_range_s_logs_their_whole_wait_from_the_start(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    started = judged_after(running) + service.logs_waited() + timedelta(seconds=30)
    deadlines.timers.clear()
    at(monkeypatch, started)

    due.arm_from_store()
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is None, (
        "a judge due when the platform started judged on Elasticsearch's first answer, before the lines the range "
        "queued while the platform VM was down arrived")

    queued_lines_arrive(relayed, running)
    at(monkeypatch, started + timedelta(seconds=30))
    deadlines.timers.run_due()
    running.refresh_from_db()

    assert running.judged_at is not None
    assert judged_body(running) == {"logs_caught_up": True, "versions_replayed": True}
    assert kept_alerts(running) == ["queued-alert"]


@pytest.mark.waits_for_the_range_s_logs
def test_a_close_keeps_the_range_until_its_ended_round_s_logs_reach_the_end(monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    pauses, returned = [], []

    def paused():
        pauses.append(1)
        if len(pauses) == 2:
            relayed.add("after-the-end", heartbeat(running.ended + timedelta(seconds=3)))

    held_return = allocations.sandbox.return_slot
    monkeypatch.setattr(service, "pause_for_logs", paused)
    monkeypatch.setattr(allocations.sandbox, "return_slot",
                        lambda *given, **named: returned.append(len(pauses)) or held_return(*given, **named))
    allocations.close_allocation(running.allocation)

    assert returned == [2], "the stack went before the range's queued lines reached Elasticsearch"
    assert Allocation.objects.get(pk=running.allocation_id).closed is not None


@pytest.mark.waits_for_the_range_s_logs
def test_a_close_returns_the_range_at_the_cap_when_its_ended_round_s_logs_never_reach_the_end(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    cap = judged_after(running) + service.logs_waited()
    pauses, returned = [], []

    def paused():
        pauses.append(1)
        assert len(pauses) < 5, "the close kept waiting for the range's logs past the cap"
        if len(pauses) == 2:
            monkeypatch.setattr(service.timezone, "now", lambda: cap)

    held_return = allocations.sandbox.return_slot
    monkeypatch.setattr(service, "pause_for_logs", paused)
    monkeypatch.setattr(allocations.sandbox, "return_slot",
                        lambda *given, **named: returned.append(len(pauses)) or held_return(*given, **named))
    allocations.close_allocation(running.allocation)

    assert returned == [2], "the stack stayed past the cap on the range's logs"
    assert Allocation.objects.get(pk=running.allocation_id).closed is not None


def close_watched(monkeypatch, running, steps):
    pauses, returned = [], []

    def paused():
        pauses.append(1)
        assert len(pauses) < 12, "the close kept waiting for the range's logs"
        steps.get(len(pauses), lambda: None)()

    held_return = allocations.sandbox.return_slot
    monkeypatch.setattr(service, "pause_for_logs", paused)
    monkeypatch.setattr(allocations.sandbox, "return_slot",
                        lambda *given, **named: returned.append(len(pauses)) or held_return(*given, **named))
    allocations.close_allocation(running.allocation)
    return returned


def moved_to(monkeypatch, when):
    monkeypatch.setattr(service.timezone, "now", lambda: when)
    at(monkeypatch, when)


@pytest.mark.waits_for_the_range_s_logs
def test_a_close_keeps_the_range_while_elasticsearch_does_not_answer_and_returns_it_once_the_queued_lines_arrive(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    past_cap = judged_after(running) + service.logs_waited() + timedelta(seconds=30)

    returned = close_watched(monkeypatch, running, {
        1: lambda: monkeypatch.setattr("telemetry.elastic.requests.post", unanswered),
        2: lambda: moved_to(monkeypatch, past_cap),
        4: lambda: (monkeypatch.setattr("telemetry.elastic.requests.post", relayed.post),
                    moved_to(monkeypatch, past_cap + service.logs_waited() - timedelta(seconds=1))),
        6: lambda: queued_lines_arrive(relayed, running),
    })

    assert returned == [6], (
        "the stack went while Elasticsearch did not answer, and the lines its VMs held in memory went with it")
    assert Allocation.objects.get(pk=running.allocation_id).closed is not None


@pytest.mark.waits_for_the_range_s_logs
def test_a_close_returns_the_range_a_whole_logs_wait_after_elasticsearch_last_did_not_answer(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    past_cap = judged_after(running) + service.logs_waited() + timedelta(seconds=30)

    returned = close_watched(monkeypatch, running, {
        1: lambda: (monkeypatch.setattr("telemetry.elastic.requests.post", unanswered),
                    moved_to(monkeypatch, past_cap)),
        3: lambda: (monkeypatch.setattr("telemetry.elastic.requests.post", relayed.post),
                    moved_to(monkeypatch, past_cap + service.logs_waited() - timedelta(seconds=1))),
        4: lambda: moved_to(monkeypatch, past_cap + service.logs_waited()),
    })

    assert returned == [4]


@pytest.mark.waits_for_the_range_s_logs
def test_a_close_returns_the_range_once_retention_s_minutes_have_passed_since_the_end_while_elasticsearch_stays_down(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    kept_until = running.ended + deadlines.retained_for()

    returned = close_watched(monkeypatch, running, {
        1: lambda: monkeypatch.setattr("telemetry.elastic.requests.post", unanswered),
        2: lambda: moved_to(monkeypatch, kept_until - timedelta(seconds=1)),
        3: lambda: moved_to(monkeypatch, kept_until),
    })

    assert returned == [3], "an outage holds a slot no longer than retention keeps a closed range's data"


@pytest.mark.waits_for_the_range_s_logs
def test_a_close_that_waits_past_its_hold_s_ten_minutes_keeps_the_slot_from_the_takeover(
        monkeypatch, running, relayed):
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    started, taken = time.time(), []

    def later(seconds):
        monkeypatch.setattr(allocations.sandbox, "clock", lambda: started + seconds)

    returned = close_watched(monkeypatch, running, {
        1: lambda: monkeypatch.setattr("telemetry.elastic.requests.post", unanswered),
        2: lambda: later(slot_builds.CLOSING_HOLD + 100),
        3: lambda: taken.extend(allocations.take_over_closes()),
        4: lambda: queued_lines_arrive(relayed, running) or monkeypatch.setattr(
            "telemetry.elastic.requests.post", relayed.post),
    })

    assert taken == [], "the takeover returned the slot while its close still waited for the range's logs"
    assert returned == [4]


def test_the_end_s_reads_mark_kali_s_command_record_once_the_round_has_ended(running, cloud):
    kali = cloud.in_slot(running.allocation.slot).box
    before = len(kali.matching(attacker.HEARTBEAT_PROGRAM))
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()

    assert running.read_at is not None
    assert len(kali.matching(attacker.HEARTBEAT_PROGRAM)) == before + 1, (
        "a line kali's record takes after the end is what tells the judge the range's logs reached it")


def test_the_judge_never_judges_inside_the_judge_delay_whatever_asks(monkeypatch, settings, running):
    settings.JUDGE_AFTER_SECONDS = 30
    at(monkeypatch, running.ends_at + timedelta(seconds=1))
    deadlines.timers.run_due()
    running.refresh_from_db()
    floor = running.ended + timedelta(seconds=30)

    deadlines.arm_judge(running, floor - timedelta(seconds=1))
    at(monkeypatch, floor - timedelta(seconds=1))
    deadlines.timers.run_due()
    assert service.judge_late(running, floor - timedelta(seconds=1)) is False
    running.refresh_from_db()
    assert running.judged_at is None
    assert deadlines.timers.armed_at(deadlines.judge(running.pk)) == floor.timestamp()

    at(monkeypatch, floor + timedelta(seconds=1))
    deadlines.timers.run_due()
    running.refresh_from_db()
    assert running.judged_at is not None
