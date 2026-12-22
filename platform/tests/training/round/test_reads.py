import json
import threading

import pytest
from django.utils import timezone

from cr import errors
from sandbox import attacker
from telemetry import alerts as alert_feed
from telemetry import events as log
from tests.shape import refused
from tests.training.round.conftest import url
from training.attack import actions as attack
from training.attack import origins
from training.models import CustomerRequest, Round
from training.round import due, lifecycle
from training.traffic import customers


@pytest.fixture
def read(monkeypatch):
    seen = []
    for module, name in ((alert_feed, "ingest_alerts"), (attack, "read_commands"), (attack, "note_missions")):
        monkeypatch.setattr(module, name, lambda found, name=name: seen.append((found.pk, name)))
    return seen


def unavailable(code: str):
    def failing(found):
        raise errors.Unavailable(code=code)

    return failing


def test_a_request_reads_what_its_answer_shows_and_only_while_the_round_runs(browser, running, beside, other, read):
    alerts, commands = [(running.pk, "ingest_alerts")], [(running.pk, "read_commands"), (running.pk, "note_missions")]
    asked = {}
    for user, path in ((running.allocation.opened_by, ""), (running.allocation.opened_by, "events/"),
                       (running.allocation.opened_by, "defence/alerts/"), (running.allocation.opened_by, "defence/state/"),
                       (other, "attack/state/"), (other, "events/")):
        browser.force_authenticate(user)
        assert browser.get(url(running, path)).status_code == 200
        asked[user.username, path] = read[:]
        read.clear()
    lifecycle.end_round(running, "ended_by_operator")
    read.clear()
    browser.force_authenticate(running.allocation.opened_by)
    browser.get(url(running, "defence/alerts/"))

    assert asked == {("learner", ""): [], ("learner", "events/"): [], ("learner", "defence/alerts/"): alerts,
                     ("learner", "defence/state/"): alerts, ("opponent", "attack/state/"): commands,
                     ("opponent", "events/"): commands}
    assert read == []


def test_the_defence_state_answers_before_its_alert_read_and_the_alert_list_waits_for_one_under_way(
        as_learner, running, read, settings, monkeypatch):
    settings.READ_IN_BACKGROUND, behind = True, []
    monkeypatch.setattr(lifecycle, "apart", lambda found, what, work: behind.append(work))

    answered = as_learner.get(url(running, "defence/state/")).status_code, read[:]
    behind[0](running)
    going = lifecycle.on_demand_locks[running.pk, lifecycle.ALERTS_READ]
    going.acquire()
    threading.Timer(0.2, going.release).start()
    as_learner.get(url(running, "defence/alerts/"))

    assert answered == (200, []) and read == [(running.pk, "ingest_alerts")] * 2


def test_a_store_that_does_not_answer_is_told_where_it_matters_and_the_rest_still_answers(as_learner, running, beside,
                                                                                         monkeypatch):
    monkeypatch.setattr(attack, "read_commands", unavailable("attacker_unavailable"))
    assert as_learner.get(url(running, "defence/alerts/")).status_code == 200
    monkeypatch.setattr(alert_feed, "ingest_alerts", unavailable("elastic_unavailable"))

    refused(as_learner.get(url(running, "defence/alerts/")), 503, "elastic_unavailable")
    assert as_learner.get(url(running, "defence/state/")).status_code == 200
    on_demand = Round.objects.get(pk=running.pk).unavailable_reads
    lifecycle.read_logs(running)
    assert on_demand and Round.objects.get(pk=running.pk).unavailable_reads != on_demand
    assert Round.objects.get(pk=beside.pk).unavailable_reads == {}


def test_one_read_that_fails_stops_no_other_and_a_round_that_ends_meanwhile_stops_them_all(running, monkeypatch):
    kept = []
    monkeypatch.setattr(origins, "keep_edge", lambda found: kept.append(found.pk))
    monkeypatch.setattr(alert_feed, "ingest_alerts", lambda found: 1 / 0)
    lifecycle.read_logs(running)
    after_a_failure = kept[:]
    stale = lifecycle.round_of(running.pk)
    monkeypatch.setattr(alert_feed, "ingest_alerts", lambda found: Round.objects.filter(pk=found.pk).update(
        phase="ended", ended=timezone.now()))
    lifecycle.read_logs(stale)

    assert after_a_failure == kept == [running.pk]


def test_an_end_is_told_first_then_cuts_the_attacker_off_and_reads_the_round_once_more_after_it(
        cloud, running, beside, read, monkeypatch):
    order, kali = [], cloud.in_slot(running.allocation.slot).box
    before = len(kali.matching(attacker.HEARTBEAT_PROGRAM))

    def noted(what: str):
        return lambda found, *given: order.append((what, lifecycle.round_of(found.pk).phase,
                                                   log.last_body(found.pk, "round.ending") == {"reason": "forfeit_attack"}))

    monkeypatch.setattr(origins, "close_edge", noted("cut"))
    monkeypatch.setattr(customers, "stop", noted("customers"))
    monkeypatch.setattr(customers, "fire_pass", noted("a benign pass"))
    monkeypatch.setattr(attack, "revoke_terminal", noted("terminal"))
    lifecycle.end_round(running, "forfeit_attack")

    assert order == [("cut", "running", True), ("customers", "ended", True), ("terminal", "ended", True)]
    assert read == [(running.pk, name) for name in ("ingest_alerts", "read_commands", "note_missions")]
    assert len(kali.matching(attacker.HEARTBEAT_PROGRAM)) == before + 1
    assert Round.objects.get(pk=running.pk).reading_since is None and Round.objects.get(pk=beside.pk).phase == "running"


def test_a_forfeit_answers_at_once_and_the_cut_and_the_end_follow_behind_it(browser, running, other, settings,
                                                                           monkeypatch):
    behind, cut = [], []
    settings.READ_IN_BACKGROUND = True
    monkeypatch.setattr(lifecycle, "apart", lambda found, what, work: behind.append(work))
    monkeypatch.setattr(origins, "close_edge", lambda found: cut.append(found.pk))
    browser.force_authenticate(other)

    answer = browser.post(url(running, "attack/forfeit/"))
    again = browser.post(url(running, "attack/forfeit/"))
    held = lifecycle.round_of(running.pk)
    before = held.phase, lifecycle.is_ending(held), cut[:]
    [closing] = behind
    closing(held)
    ended = lifecycle.round_of(running.pk)

    assert answer.json() == {"ended": None, "reason": "forfeit_attack"} and before == ("running", True, [])
    refused(again, 409, "round_closed")
    assert cut == [running.pk] and (ended.phase, ended.end_reason) == ("ended", "forfeit_attack")


def test_the_last_reads_wait_for_one_still_under_way_and_for_no_other_round_s_and_a_restart_goes_on_with_them(
        running, beside, read, monkeypatch):
    waited = []

    def the_holder_finishes(found, since, until):
        waited.append(found.pk)
        assert waited.count(found.pk) < 3, "still waits though nobody reads this round"
        Round.objects.filter(pk=found.pk).update(reading_since=None)

    monkeypatch.setattr(lifecycle, "wait_for_change", the_holder_finishes)
    Round.objects.filter(pk=running.pk).update(reading_since=timezone.now())
    lifecycle.end_round(running, "ended_by_operator")
    under_way = {"ending_since": timezone.now(), "reading_since": timezone.now()}
    Round.objects.filter(pk=beside.pk).update(phase="ended", ended=timezone.now(), **under_way)
    again = lifecycle.end_reads(lifecycle.round_of(running.pk), wait=True)
    before_the_restart = waited[:], read.count((running.pk, "ingest_alerts"))
    Round.objects.filter(pk=running.pk).update(**under_way)
    due.arm_from_store()

    assert before_the_restart == ([running.pk], 1) and again is False
    assert sorted(waited[1:]) == sorted([running.pk, beside.pk])
    assert not Round.objects.exclude(ending_since=None).exists()


def test_a_restarted_platform_puts_a_running_round_s_addresses_back_into_a_rebooted_edge(cloud, running, beside):
    edge, over = cloud.in_slot(running.allocation.slot).edge, cloud.in_slot(beside.allocation.slot).edge
    origins.marked_spent(running, origins.wearing(running).ip, timezone.now(), "deny")
    attack.next_origin(running, running.players.get(side="attack"))
    lifecycle.end_round(beside, "ended_by_operator")
    loads = len(edge.matching("nft -f -"))
    due.arm_from_store()
    untouched = len(edge.matching("nft -f -"))
    held = {name: set(addresses) for name, addresses in edge.sets.items()}
    emptied = len(over.matching("nft -f -"))
    edge.rebooted()

    due.arm_from_store()

    assert held["pool"] and held["spent"] and edge.sets == held
    assert untouched == loads and len(over.matching("nft -f -")) == emptied


def test_the_round_s_customers_play_its_benign_requests_and_their_records_become_its_customer_requests(
        cloud, running, beside):
    slot = cloud.in_slot(running.allocation.slot)
    [started] = slot.customers.matching("systemctl start cr-customers.service")
    plan = json.loads(started.stdin)
    people = [index for index, user in enumerate(plan["users"]) if user["kind"] == "person"]
    slot.customers.answer("cr.records=", 'cr.records=\n{"marker": "m1", "action": "home", "method": "GET", "path": "/", '
                                         '"status": 200, "sent_at": "2026-11-20T00:00:00+00:00"}\n\n=cr.records\n')
    customers.pull(running)

    assert {one["action"] for one in plan["flows"] if one["user"] in people} - {customers.READ} == set(
        running.snapshot["round"]["benign_cases"])
    assert not slot.box.matching("cr-customers")
    assert list(CustomerRequest.objects.filter(marker="m1").values_list("round", "benign_case")) == [(running.pk, None)]
    running.snapshot["round"]["benign_cases"] = []
    slot.customers.sent.clear()
    assert customers.start(running) is False and not slot.customers.matching("systemctl start cr-customers.service")
