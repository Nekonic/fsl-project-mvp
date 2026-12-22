import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests
from django.conf import settings
from django.utils import timezone

from sandbox import crs, slot_builds
from sandbox import notices as wire
from scoring.models import ObjectiveLoss
from telemetry import events as log
from telemetry.models import Detection
from testing.fakes import FakeElastic
from tests.shape import refused
from tests.training.round.conftest import keep_ready, pvp, url
from training.defence import rules
from training.models import Allocation, Round, RoundRecord, RuleSet
from training.round import allocation as allocations
from training.round import deadlines, due, lifecycle, notices
from training.traffic import customers

PLATFORM = Path(__file__).resolve().parents[3]


def armed(key) -> float | None:
    return deadlines.timers.armed_at(key)


def judged_after(found) -> datetime:
    return found.ended + timedelta(seconds=settings.JUDGE_AFTER_SECONDS)


@pytest.fixture
def later(beside):
    Round.objects.filter(pk=beside.pk).update(started=beside.started + timedelta(hours=1),
                                              ends_at=beside.ends_at + timedelta(hours=1))
    Allocation.objects.filter(pk=beside.allocation_id).update(expires_at=beside.ends_at + timedelta(hours=2))
    beside.refresh_from_db()
    deadlines.arm_round_end(beside)
    deadlines.arm_expiry(Allocation.objects.get(pk=beside.allocation_id))
    return beside


def test_a_round_ends_at_its_limit_and_is_judged_and_kept_after_the_delay_with_no_request(
        as_learner, running, later, moved_to, settings):
    settings.JUDGE_AFTER_SECONDS = 30
    seen = []
    for when in (running.ends_at - timedelta(seconds=1), running.ends_at + timedelta(seconds=9),
                 running.ends_at + timedelta(seconds=29), running.ends_at + timedelta(seconds=31)):
        moved_to(when)
        running.refresh_from_db()
        seen.append((running.phase, running.read_at is not None, running.judged_at is not None))
        lifecycle.judge_late(running, when)
    later.refresh_from_db()

    assert seen == [("running", False, False), ("ended", True, False), ("ended", True, False), ("ended", True, True)]
    assert (running.ended, running.end_reason, running.ending_since) == (running.ends_at, "time_limit", None)
    assert later.phase == "running" and as_learner.get(url(running)).json()["end_reason"] == "time_limit"
    assert list(RoundRecord.objects.values_list("round_number", flat=True)) == [running.pk]
    for side in ("attack", "defence"):
        told = [(one["kind"], one["body"]) for one in log.after(running.pk, 0, log.Viewer(sides=frozenset({side}))).events]
        assert ("round.ended", {"reason": "time_limit"}) in told and "round.judged" in dict(told)


def test_after_a_restart_every_round_goes_on_from_where_it_stood(running, later, allocation, make_user, cloud, moved_to):
    cloud.slots = 4
    keep_ready({})
    now = timezone.now()

    def another(name: str, **stood) -> Round:
        held = allocations.open_allocation(make_user(name), "w1")
        deadlines.advance_slot_build(held.slot)
        found = lifecycle.start_round(pvp(held, make_user(f"{name}-attacker"), held.opened_by))
        Round.objects.filter(pk=found.pk).update(**stood)
        return found

    unread = another("unread", phase="ended", ended=now, ending_since=now - timedelta(minutes=5),
                     reading_since=now - lifecycle.READ_ABANDONED - timedelta(minutes=1))
    judging = another("judging", phase="ended", ended=now - timedelta(minutes=2),
                      reading_since=now - timedelta(seconds=30))
    limit = now - timedelta(seconds=1)
    Round.objects.filter(pk=running.pk).update(started=limit - timedelta(seconds=900), ends_at=limit)
    deadlines.timers.clear()

    due.arm_from_store()
    deadlines.timers.run_due()
    for found in (unread, running, later):
        found.refresh_from_db()

    assert (running.phase, running.end_reason, running.ended) == ("ended", "time_limit", limit)
    assert unread.read_at is not None and unread.ending_since is None and armed(deadlines.judge(unread.pk))
    assert later.phase == "running" and armed(deadlines.round_end(later.pk)) == later.ends_at.timestamp()
    assert armed(deadlines.benign_pass(later.pk)) and armed(deadlines.expiry(allocation.pk)) and armed(deadlines.POOL_CHECK)
    moved_to(now + lifecycle.READ_ABANDONED)
    judging.refresh_from_db()
    assert judging.judged_at is not None


@pytest.mark.parametrize("said, ended_as", [("forfeit_attack", "forfeit_attack"), (None, "")])
def test_an_end_its_process_left_is_taken_over_and_with_no_reason_said_the_round_runs_to_its_limit(
        running, later, moved_to, said, ended_as):
    assert lifecycle.mark_ending(running)
    if said:
        log.append(running.pk, "round.ending", {"reason": said})
    left = running.ending_since + lifecycle.END_ABANDONED
    deadlines.timers.clear()

    due.arm_from_store()
    assert armed(deadlines.round_end(running.pk)) == left.timestamp()
    moved_to(left + timedelta(seconds=1))
    running.refresh_from_db()
    assert (running.end_reason, running.phase) == (ended_as, "ended" if said else "running")
    moved_to(running.ends_at + timedelta(seconds=1))
    running.refresh_from_db()
    later.refresh_from_db()

    assert (running.phase, running.end_reason) == ("ended", ended_as or "time_limit") and later.phase == "running"


def test_a_limit_reached_while_another_ender_holds_the_round_ends_it_when_that_ender_never_finishes(running, moved_to):
    marked = running.ends_at - timedelta(seconds=30)
    Round.objects.filter(pk=running.pk).update(ending_since=marked)

    moved_to(running.ends_at + timedelta(seconds=1))
    held = Round.objects.get(pk=running.pk).phase, armed(deadlines.round_end(running.pk))
    moved_to(marked + lifecycle.END_ABANDONED + timedelta(seconds=1))
    running.refresh_from_db()

    assert held == ("running", (marked + lifecycle.END_ABANDONED).timestamp())
    assert (running.phase, running.end_reason) == ("ended", "time_limit")


def test_an_attack_after_the_limit_is_refused_and_the_timer_not_the_refusal_ends_the_round(browser, running, other):
    Round.objects.filter(pk=running.pk).update(ends_at=timezone.now() - timedelta(seconds=1))
    browser.force_authenticate(other)

    refused(browser.post(url(running, "attack/origins/next/")), 409, "round_closed")
    refused(browser.post(url(running, "attack/requests/"), {"method": "GET", "path": "/"}, format="json"), 409,
            "round_closed")
    assert Round.objects.get(pk=running.pk).phase == "running"


def test_each_benign_pass_sends_every_case_once_from_a_customer_s_address_a_minute_apart(cloud, running, later,
                                                                                       moved_to, monkeypatch):
    slot, began = cloud.in_slot(running.allocation.slot), timezone.now()
    attack_addresses = {origin.ip for origin in running.origins.all()}

    deadlines.timers.run_due()
    sent = list(running.customer_requests.exclude(benign_case=None))
    due.pass_benign(running.pk)
    deadlines.timers.run_due()
    once = customers.passes(running)
    monkeypatch.setattr(customers, "fire_pass", lambda found: (_ for _ in ()).throw(OSError("no answer")))
    moved_to(began + timedelta(seconds=customers.BENIGN_EVERY_S + 5))
    after_a_failure = armed(deadlines.benign_pass(running.pk))

    assert sorted(one.benign_case for one in sent) == sorted(customers.benign_cases(running)) != []
    for one in sent:
        [asked] = [line for line in slot.customers.matching(f"X-Request-ID: {one.marker}") if "/dev/null" in line.argv]
        assert f"--interface {one.source_ip}" in asked.text and one.source_ip not in attack_addresses
        assert not slot.box.matching(one.marker)
    assert once == customers.passes(running) == 1
    assert after_a_failure >= (began + timedelta(seconds=2 * customers.BENIGN_EVERY_S)).timestamp()


@pytest.mark.parametrize("cases_kept", [True, False])
def test_a_reload_that_denies_every_origin_spends_them_then_and_ends_the_round_after_one_full_benign_pass(
        cloud, running, later, cases_kept):
    if not cases_kept:
        running.snapshot["round"]["benign_cases"] = []
        running.save(update_fields=["snapshot"])
    gateway = cloud.in_slot(running.allocation.slot).defence.gateway
    gateway.edited(crs.WafConfig().files[3], "".join(f"deny {one.ip};\n" for one in running.origins.all()), reloaded=True)

    notices.heard(wire.Notice("waf", running.allocation.slot, wire.WAF_RELOAD, ""))
    at_the_reload = Round.objects.get(pk=running.pk).phase
    due.pass_benign(running.pk)
    running.refresh_from_db()
    later.refresh_from_db()

    version = RuleSet.objects.filter(round=running, engine="waf", source="terminal").get()
    assert set(running.origins.values_list("spent_at", "spent_by")) == {(version.took_effect, "deny")}
    assert at_the_reload == ("running" if cases_kept else "ended")
    assert (running.phase, running.end_reason) == ("ended", "origins_spent")
    assert customers.passes(running) == int(cases_kept) and later.phase == "running"


def test_an_expiry_timer_closes_its_range_at_the_expiry_a_heartbeat_moved_and_not_while_a_check_keeps_it_open(
        allocation, make_user, moved_to):
    held = allocations.open_allocation(make_user("second"), "w2")
    first, moved = held.expires_at, held.expires_at + timedelta(minutes=10)
    Allocation.objects.filter(pk=held.pk).update(expires_at=moved)
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=moved + timedelta(hours=1))

    moved_to(first + timedelta(seconds=1))
    early = Allocation.objects.get(pk=held.pk).closed, armed(deadlines.expiry(held.pk))
    with allocations.keeping_open(held):
        moved_to(moved + timedelta(seconds=1))
        kept_open = Allocation.objects.get(pk=held.pk).closed
    deadlines.timers.run_due()
    held.refresh_from_db()

    assert early == (None, moved.timestamp()) and kept_open is None
    assert held.closed is not None and held.closed_reason == "allocation_expired"
    assert Allocation.objects.get(pk=allocation.pk).closed is None


def test_closed_ranges_share_one_retention_timer_that_prunes_each_in_its_turn(allocation, make_user, moved_to):
    second = allocations.open_allocation(make_user("second"), "w2")
    for held in (allocation, second):
        allocations.close_allocation(held)
    first, turn = Allocation.objects.get(pk=allocation.pk).closed, timedelta(minutes=30)
    Allocation.objects.filter(pk=second.pk).update(closed=first + turn)

    assert [key for key in deadlines.timers.keys() if key[0] == deadlines.RETAINED] == [deadlines.RETENTION]
    left = []
    for when in (first, first + turn):
        assert armed(deadlines.RETENTION) == (when + deadlines.retained_for()).timestamp()
        moved_to(when + deadlines.retained_for() + timedelta(seconds=1))
        left.append(list(Allocation.objects.values_list("pk", flat=True)))
    assert left == [[second.pk], []]


def heartbeat(when) -> dict:
    return {"@timestamp": when.isoformat(), "event": {"module": "kali_audit"},
            "audit": {"record": 'type=SYSCALL msg=audit(1.0:1): key="heartbeat"'}}


def queued_alert(when, marker: str, sender: str = "198.51.100.9") -> dict:
    raised = when.isoformat()
    return {"@timestamp": raised, "timestamp": raised, "event": {"module": "suricata"}, "event_type": "alert",
            "src_ip": sender, "alert": {"signature_id": 1001, "signature": "SQL injection in search"},
            "http": {"url": "/search/?q=x", "request_headers": [{"name": "X-Request-ID", "value": marker}]}}


def unanswered(*given, **named):
    raise requests.ConnectionError("refused")


@pytest.fixture
def logs(running, monkeypatch, settings):
    settings.LOGS_WAIT_SECONDS = 300
    held = FakeElastic()

    def up():
        monkeypatch.setattr("telemetry.elastic.requests.post", held.post)

    def arrive():
        up()
        held.add("queued-alert", queued_alert(running.ended - timedelta(seconds=5), "queued"))
        held.add("after-the-end", heartbeat(running.ended + timedelta(seconds=10)))

    up()
    lifecycle.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    held.add("before-the-end", heartbeat(running.ended - timedelta(seconds=20)))
    return {"up": up, "arrive": arrive, "down": lambda: monkeypatch.setattr("telemetry.elastic.requests.post", unanswered),
            "restart": lambda: (deadlines.timers.clear(), due.arm_from_store()),
            "scratch gone": lambda: monkeypatch.setattr(rules, "replay_waf_versions", unanswered)}


@pytest.mark.waits_for_the_range_s_logs
@pytest.mark.parametrize("happened, judged_at, caught_up, replayed", [
    ({0: None, 90: "arrive"}, 90, True, True),
    ({0: None, 299: None, 305: None}, 305, False, True),
    ({0: "down", 330: None, 335: "up", 390: "arrive"}, 390, True, True),
    ({0: "down", 330: None, 335: "up", 629: None, 635: None}, 635, False, True),
    ({330: "restart", 360: "arrive"}, 360, True, True),
    ({0: "arrive"}, 0, True, True),
    ({-1: "arrive", 0: "scratch gone", 300: None}, 300, True, False)],
    ids=["late", "never", "after an outage", "never after an outage", "after a restart", "in time", "no replay"])
def test_the_judge_waits_for_the_range_s_logs_and_judges_without_them_five_minutes_after_elasticsearch_answered(
        running, moved_to, monkeypatch, logs, happened, judged_at, caught_up, replayed):
    floor = judged_after(running)

    for seconds, what in happened.items():
        monkeypatch.setattr(deadlines.timers, "now", lambda: (floor + timedelta(seconds=seconds)).timestamp())
        if what:
            logs[what]()
        moved_to(floor + timedelta(seconds=seconds))
        running.refresh_from_db()
        assert (running.judged_at is not None) == (seconds == judged_at), seconds
        if seconds < judged_at and seconds >= 0:
            assert armed(deadlines.judge(running.pk)) == (floor + timedelta(seconds=seconds) + lifecycle.LOGS_POLL).timestamp()

    assert log.last_body(running.pk, "round.judged") == {"logs_caught_up": caught_up, "versions_replayed": replayed}
    assert list(Detection.objects.filter(round=running).values_list("detection_id", flat=True)) == [
        "queued-alert"] * caught_up


def test_an_alert_that_reaches_only_the_judge_s_read_still_shows_the_defender_its_loss_was_seen(
        browser, running, learner, other, moved_to, monkeypatch):
    held = FakeElastic()
    monkeypatch.setattr("telemetry.elastic.requests.post", held.post)
    browser.force_authenticate(other)
    sent = browser.post(url(running, "attack/requests/"), {"method": "GET", "path": "/search/?q=x"}, format="json").json()
    taken = timezone.now()
    ObjectiveLoss.objects.create(round=running, key="board-auth-user-admin", name="admin", achieved_at=taken)
    lifecycle.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    held.add("late", queued_alert(taken - timedelta(milliseconds=1), sent["marker"], sent["remaining"]["origin"]["ip"]))

    moved_to(judged_after(running))

    browser.force_authenticate(learner)
    shown = {one["key"]: one["seen"] for one in browser.get(url(running, "defence/state/")).json()["objectives"]}
    assert shown["board-auth-user-admin"] is True and list(shown.values()).count(True) == 1


@pytest.mark.waits_for_the_range_s_logs
@pytest.mark.parametrize("happened, returned_at", [
    ({2: (3, "arrive")}, 2), ({2: (300, None)}, 2),
    ({1: (0, "down"), 2: (330, None), 4: (629, "up"), 6: (629, "arrive")}, 6),
    ({1: (330, "down"), 3: (629, "up"), 4: (630, None)}, 4),
    ({1: (0, "down"), 2: ("retained", None)}, 2)],
    ids=["late", "never", "after an outage", "never after an outage", "down for good"])
def test_a_closing_range_stands_until_its_round_s_logs_are_in_or_their_wait_is_over(
        running, monkeypatch, logs, happened, returned_at):
    pauses, returned, returning = [], [], allocations.sandbox.return_slot

    def paused():
        pauses.append(1)
        assert len(pauses) < 12, "the close kept waiting for the range's logs"
        seconds, what = happened.get(len(pauses), (None, None))
        if seconds is not None:
            when = running.ended + deadlines.retained_for() if seconds == "retained" else (
                judged_after(running) + timedelta(seconds=seconds))
            monkeypatch.setattr(timezone, "now", lambda: when)
            monkeypatch.setattr(deadlines.timers, "now", lambda: when.timestamp())
        if what:
            logs[what]()

    monkeypatch.setattr(lifecycle, "pause_for_logs", paused)
    monkeypatch.setattr(allocations.sandbox, "return_slot",
                        lambda *given, **named: returned.append(len(pauses)) or returning(*given, **named))
    allocations.close_allocation(running.allocation)

    assert returned == [returned_at]


@pytest.mark.waits_for_the_range_s_logs
def test_a_close_that_waits_past_its_hold_keeps_its_slot_from_the_takeover(running, monkeypatch, logs):
    past_the_hold, pauses, taken = time.time() + slot_builds.CLOSING_HOLD + 100, [], []

    def waited():
        pauses.append(1)
        if len(pauses) == 1:
            monkeypatch.setattr(allocations.sandbox, "clock", lambda: past_the_hold)
        elif len(pauses) == 2:
            taken.append(allocations.take_over_closes())
        else:
            logs["arrive"]()

    monkeypatch.setattr(lifecycle, "pause_for_logs", waited)
    allocations.close_allocation(running.allocation)

    assert taken == [[]] and len(pauses) == 3
    assert Allocation.objects.get(pk=running.allocation_id).closed is not None


@pytest.mark.parametrize("held, all_ready, next_look", [
    ({"state": slot_builds.STARTING, "deadline": 1120.0}, False, 1120.0),
    ({"state": slot_builds.BUILDING, "deadline": 2800.0}, False, 1000.0 + deadlines.BUILD_FOLLOW_SECONDS),
    ({"state": slot_builds.BUILDING, "deadline": 1002.0}, False, 1002.0),
    ({"state": slot_builds.BUILDING, "deadline": 2800.0, "stood": True}, False, 2800.0),
    ({"state": slot_builds.BUILDING, "deadline": 2800.0, "stood": True}, True, 1000.0 + deadlines.TARGET_POLL_SECONDS),
    ({"state": slot_builds.CONFIGURING, "deadline": 2800.0, "stood": True}, False, 1000.0 + deadlines.READY_RETRY_SECONDS),
    ({"state": slot_builds.DELETING, "deadline": 995.0}, False, 1000.0 + deadlines.GONE_POLL_SECONDS),
    ({"state": slot_builds.DELETING, "deadline": 1001.0}, False, 1001.0),
    ({"state": slot_builds.IDLE}, False, None)])
def test_a_slot_s_build_is_looked_at_again_when_something_can_have_changed(monkeypatch, held, all_ready, next_look):
    monkeypatch.setattr(deadlines.timers, "now", lambda: 1000.0)
    deadlines.arm_step(slot_builds.SlotBuild(slot=3, state=slot_builds.BUILDING), 990.0, 1000.0)
    for role in deadlines.READY_ROLES if all_ready else ():
        deadlines.slot_said_ready(3, role)

    deadlines.followed(slot_builds.SlotBuild(slot=3, **held))

    assert armed(deadlines.slot_build_timer(3)) == next_look


def test_a_delete_heat_keeps_running_is_asked_about_less_and_less(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(deadlines.timers, "now", lambda: clock[0])
    deleting = slot_builds.SlotBuild(slot=3, state=slot_builds.DELETING, deadline=995.0)
    looks = []
    for passed in (0.0, deadlines.GONE_WAIT_SECONDS):
        clock[0] += passed
        deadlines.followed(deleting)
        looks.append(armed(deadlines.slot_build_timer(3)) - clock[0])

    assert looks == [deadlines.GONE_POLL_SECONDS, slot_builds.DELETE_RETRY_FIRST]


def test_a_slot_s_build_takes_one_step_at_a_time_and_waits_on_the_target_once_every_other_box_said_ready(
        monkeypatch, settings):
    settings.READ_IN_BACKGROUND = True
    entered, release, steps = threading.Event(), threading.Event(), []

    def advance(number, wait=0.0):
        steps.append((number, wait, armed(deadlines.slot_build_timer(number))))
        if len(steps) == 1:
            entered.set()
            release.wait(5)
        return slot_builds.SlotBuild(slot=number, state=slot_builds.BUILDING, deadline=9e9, stood=True)

    monkeypatch.setattr(allocations.sandbox, "advance_slot", advance)
    *first, last = sorted(deadlines.READY_ROLES)
    for role in first:
        deadlines.slot_said_ready(3, role)
    stepping = threading.Thread(target=deadlines.advance_slot_build, args=(3,))
    stepping.start()
    assert entered.wait(5)
    deadlines.slot_said_ready(3, last)
    deadlines.arm(deadlines.slot_build_timer(3), 0.0)
    for number in (3, 3, 4):
        deadlines.advance_slot_build(number)
    during = [number for number, _, _ in steps]
    release.set()
    stepping.join(5)

    assert during == [3, 4]
    assert steps == [(3, 0.0, None), (4, 0.0, None), (3, deadlines.TARGET_WAIT_SECONDS, None)]


SERVED = """
import json, threading
threading.Thread.start = lambda self: None
import cr.wsgi
from training.round import deadlines
print(json.dumps([sorted(deadlines.KINDS), sorted(deadlines.handlers)]))
"""


def test_the_serving_process_has_a_handler_for_every_kind_of_timer():
    ran = subprocess.run([sys.executable, "-c", SERVED], cwd=PLATFORM, capture_output=True, text=True, timeout=120,
                         env={**os.environ, "DJANGO_DEBUG": "1"})

    assert ran.returncode == 0, ran.stderr[-2000:]
    kinds, handled = json.loads(ran.stdout.strip().splitlines()[-1])
    assert kinds == handled != []
