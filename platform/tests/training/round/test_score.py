import contextlib
import threading
from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from scoring.models import ObjectiveLoss
from telemetry import alerts as alert_feed
from telemetry.models import Event
from testing.fakes import W1_TRUTH, FakeElastic
from tests.shape import refused
from tests.training.round.conftest import pvp, url
from training.attack import actions as attack
from training.models import Action, Round
from training.round import lifecycle, records

LOOT = [{"username": name, "hash": value} for name, value in W1_TRUTH.items()]


def alert(marker: str, when) -> dict:
    stamp = when.isoformat().replace("+00:00", "Z")
    return {"@timestamp": stamp, "timestamp": stamp, "event": {"module": "suricata"}, "event_type": "alert",
            "src_ip": "5.188.10.10", "alert": {"signature_id": 1001, "signature": "SQL injection in search"},
            "http": {"url": "/search/?q=x", "request_headers": [{"name": "X-Request-ID", "value": marker}]}}


@pytest.fixture
def es(monkeypatch):
    held = FakeElastic()
    monkeypatch.setattr("telemetry.elastic.requests.post", held.post)
    return held


def fired(browser, found, attacker, case: str) -> dict:
    browser.force_authenticate(attacker)
    answer = browser.post(url(found, "attack/cases/"), {"case": case}, format="json")
    assert answer.status_code == 202, answer.content
    return answer.json()


def looted(browser, found, rows: list[dict]) -> dict:
    return browser.post(url(found, "attack/loot/"), {"value": rows}, format="json").json()


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_a_player_reads_the_score_once_the_round_is_ending_and_only_staff_pick_its_correlation(
        browser, allocation, other, make_user, staff, side):
    outsider = make_user("outsider")
    seats = {"attack": other, "defence": make_user("defender")}
    found = lifecycle.start_round(pvp(allocation, seats["attack"], seats["defence"]))

    def asked(user, query: str = ""):
        browser.force_authenticate(user)
        return browser.get(url(found, f"score/{query}"))

    refused(asked(seats[side]), 409, "round_running")
    refused(asked(outsider), 403, "not_a_player")
    assert "lost" in asked(allocation.opened_by).json()["objectives"]
    lifecycle.mark_ending(found)
    assert asked(seats[side]).json()["pending"] is True
    refused(asked(seats[side], "?correlation=window"), 403, "not_staff", path="correlation")
    assert asked(staff, "?correlation=window").status_code == 200


def test_an_opener_who_plays_reads_the_score_only_after_the_end(browser, allocation, other):
    found = lifecycle.start_round(pvp(allocation, allocation.opened_by, other))
    browser.force_authenticate(allocation.opened_by)

    refused(browser.get(url(found, "score/")), 409, "round_running")


def test_what_the_attacker_dumps_is_lost_only_when_it_is_handed_in_and_the_last_objective_ends_the_round(
        cloud, browser, running, beside, other, es):
    fired(browser, running, other, "board-sqli-orderby-sqlmap")
    run = fired(browser, running, other, "board-sqli-orderby-sqlmap")
    cloud.in_slot(running.allocation.slot).box.answer(f"/{run['run']}/output",
                                                      f"cr.exit=0\ncr.output=\nadmin | {W1_TRUTH['admin']}\n")
    dumped = browser.get(url(running, f"attack/tools/{run['run']}/")).json()
    Action.objects.create(round=beside, player=beside.players.get(side="attack"), kind="case", marker="another-round",
                          case_id="board-sqli-orderby-sqlmap", correlation="marker", source_ip="10.0.0.1",
                          started=timezone.now(), ended=timezone.now(), malicious=True, meta={})
    es.add("s1", alert(run["marker"], timezone.now()))
    lifecycle.read_on_demand(running, lifecycle.ALERTS_READ)
    alerted = running.detections.filter(marker=run["marker"]).exists()
    before = ObjectiveLoss.objects.count()
    blank = looted(browser, running, [LOOT[0], {"username": "", "hash": "h2"}])
    one_row = looted(browser, running, LOOT[:1])
    running.refresh_from_db()
    then = running.phase
    every_row = looted(browser, running, LOOT)
    running.refresh_from_db()
    beside.refresh_from_db()

    assert dumped["done"] is True and W1_TRUTH["admin"] in dumped["output"] and alerted and before == 0
    assert (blank["lost"], blank["refused"], blank["blank_usernames"]) == (False, "blank_usernames", 1)
    assert [one["verdict"] for one in blank["rows"]] == ["unchecked", "blank_username"]
    assert (one_row["lost"], then, every_row["lost"]) == (True, "running", True)
    assert {one.body["attributed_marker"] for one in Event.objects.filter(round_id=running.pk, kind="objective.lost")} == {
        run["marker"]}
    assert (running.phase, running.end_reason) == ("ended", "all_objectives_lost") and beside.phase == "running"


@pytest.mark.django_db(transaction=True)
def test_a_result_several_pages_ask_for_at_once_is_worked_out_once(running, learner, es, monkeypatch):
    lifecycle.end_round(running, "ended_by_operator")
    both, worked_out, score, answers = threading.Barrier(2), [], lifecycle.referee.score, []

    def read_by_both(*given):
        worked_out.append(True)
        with contextlib.suppress(threading.BrokenBarrierError):
            both.wait(0.5)
        return score(*given)

    def page():
        browser = APIClient()
        browser.force_authenticate(learner)
        answers.append(browser.get(url(running, "score/")).json()["objectives"])
        connection.close()

    monkeypatch.setattr(lifecycle.referee, "score", read_by_both)
    pages = [threading.Thread(target=page) for _ in range(2)]
    for one in pages:
        one.start()
    for one in pages:
        one.join(10)

    assert len(worked_out) == 1 and len(answers) == 2 and answers[0] == answers[1]


def test_the_score_counts_this_round_s_actions_and_alerts_up_to_its_end_even_when_they_arrive_later(
        browser, running, beside, other, learner, es, moved_to, settings):
    settings.JUDGE_AFTER_SECONDS = 30
    marker = fired(browser, running, other, "board-sqli-search")["marker"]
    for found, path in ((running, "/?q=free"), (beside, "/?q=another-round")):
        attack.send(found, found.players.get(side="attack"), "GET", path)
    alerted = timezone.now()
    lifecycle.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    after = running.ended + timedelta(seconds=1)
    Action.objects.create(round=running, player=running.players.get(side="attack"), kind="request", marker="late",
                          correlation="marker", source_ip="10.0.0.1", started=after, ended=after, meta={})
    es.add("s1", alert(marker, alerted))
    es.add("s2", alert(marker, after))
    browser.force_authenticate(learner)

    early = browser.get(url(running, "score/")).json()
    moved_to(running.ended + timedelta(seconds=30))
    running.refresh_from_db()
    late = browser.get(url(running, "score/")).json()
    scored = lifecycle.referee.up_to_the_end(running, [], alert_feed.detections(running))[1]

    assert (early["pending"], late["pending"]) == (True, False)
    assert [(one["actions"], one["alerts"]) for one in late["free_actions"]["by_origin"]] == [(1, 0)]
    assert late["objectives"]["lost"] == [] and late["objectives"]["kept"]
    assert [one.marker for one in scored] == [marker]
    assert Event.objects.filter(round_id=running.pk, kind="round.judged").count() == 1


def test_an_ended_round_s_score_is_worked_out_ahead_and_again_only_after_a_read_or_the_judge(running, monkeypatch):
    worked, read = [], []
    working, reading = lifecycle.score_over, alert_feed.detections
    monkeypatch.setattr(lifecycle, "score_over", lambda *given, **named: worked.append(1) or working(*given, **named))
    monkeypatch.setattr(alert_feed, "detections", lambda found: read.append(1) or reading(found))
    lifecycle.end_round(running, "ended_by_operator")
    read.clear()
    counted = []
    for change in ({}, {"reading_since": timezone.now()}, {"read_at": timezone.now()}, {"judged_at": timezone.now()}):
        Round.objects.filter(pk=running.pk).update(**change)
        records.work_out_ahead(Round.objects.get(pk=running.pk))
        for _ in range(2):
            lifecycle.score(Round.objects.get(pk=running.pk))
        counted.append(len(worked))
    kept = records.keep(Round.objects.get(pk=running.pk))

    assert counted == [1, 1, 2, 3] and len(read) == 3
    assert kept.debrief["timeline"] and len(worked) == len(read) == 3
