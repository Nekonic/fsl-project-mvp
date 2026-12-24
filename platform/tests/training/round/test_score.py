import contextlib
import threading
from datetime import datetime, timedelta

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from cr import errors
from scoring.models import ObjectiveLoss
from telemetry import alerts as alert_feed
from telemetry.models import Event
from testing.fakes import W1_TRUTH, FakeElastic
from tests.shape import refused
from tests.training.round.conftest import pvp, url
from training.attack import actions as attack
from training.models import Action, Mistake, Round, ToolRun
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
def test_a_player_reads_the_score_once_the_round_is_ending(browser, allocation, other, make_user, side):
    outsider = make_user("outsider")
    seats = {"attack": other, "defence": make_user("defender")}
    found = lifecycle.start_round(pvp(allocation, seats["attack"], seats["defence"]))

    def asked(user):
        browser.force_authenticate(user)
        return browser.get(url(found, "score/"))

    refused(asked(seats[side]), 409, "round_running")
    refused(asked(outsider), 403, "not_a_player")
    assert "lost" in asked(allocation.opened_by).json()["objectives"]
    lifecycle.mark_ending(found)
    assert asked(seats[side]).json()["pending"] is True


def test_an_opener_who_plays_reads_the_score_only_after_the_end(browser, allocation, other):
    found = lifecycle.start_round(pvp(allocation, allocation.opened_by, other))
    browser.force_authenticate(allocation.opened_by)

    refused(browser.get(url(found, "score/")), 409, "round_running")


def test_what_the_attacker_dumps_is_lost_while_the_round_runs_only_when_handed_in_and_the_last_objective_ends_it(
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


PARTIAL, ADMIN, FULL = "board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"


def dumped(browser, found, attacker, cloud, names) -> dict:
    run = fired(browser, found, attacker, "board-sqli-orderby-sqlmap")
    began = timezone.now() - timedelta(minutes=5)
    ToolRun.objects.filter(pk=run["run"]).update(started=began)
    Action.objects.filter(pk=run["action"]).update(started=began)
    exited = (began + timedelta(minutes=3)).replace(microsecond=250000)
    output = "".join(f"| {name} | {W1_TRUTH[name]} |\n" for name in names).encode()
    cloud.in_slot(found.allocation.slot).box.answer(
        "date -r", f"cr.run={run['run']} {exited.timestamp():.6f} {len(output)}\n".encode() + output)
    return {**run, "exited": exited}


def test_values_an_answer_of_the_round_held_and_nobody_handed_in_are_lost_at_the_end_at_the_time_they_left(
        cloud, browser, running, beside, other, learner, es):
    run = dumped(browser, running, other, cloud, W1_TRUTH)
    looted(browser, running, LOOT[:1])
    handed_in = set(ObjectiveLoss.objects.filter(round=running).values_list("key", flat=True))

    lifecycle.end_round(running, "time_limit")

    browser.force_authenticate(learner)
    result = browser.get(url(running, "score/")).json()["objectives"]
    [found] = [one for one in result["lost"] if one["key"] not in handed_in]
    assert result["kept"] == [] and {found["key"], *handed_in} == {PARTIAL, ADMIN, FULL}
    assert (datetime.fromisoformat(found["fell_at"]), found["timed_by"], found["submitted_at"], found["penalty"],
            found["attributed_marker"]) == (run["exited"], "answer", None, False, run["marker"])
    assert Round.objects.get(pk=running.pk).end_reason == "time_limit"
    assert not ObjectiveLoss.objects.filter(round=beside).exists()


def test_a_page_that_showed_a_value_loses_at_the_end_only_what_that_value_takes(cloud, browser, running, other, es):
    box = cloud.in_slot(running.allocation.slot).box
    box.answer("cr.status=", f"HTTP/1.1 200 OK\r\n\r\n{W1_TRUTH['admin']}\ncr.status=200\n")
    sent = attack.send(running, running.players.get(side="attack"), "GET", "/search/")

    lifecycle.end_round(running, "time_limit")

    page = Action.objects.get(pk=sent.action)
    assert {one.key: (one.achieved_at, one.timed_marker) for one in ObjectiveLoss.objects.filter(round=running)} == {
        key: (page.ended, sent.marker) for key in (PARTIAL, ADMIN)}
    assert not box.matching("date -r"), "a round with no tool run asks the box for no answer"


def test_what_the_attacker_took_before_the_third_mistake_is_no_penalty(cloud, browser, running, other, es):
    dumped(browser, running, other, cloud, ["admin"])
    for version in range(2, 5):
        Mistake.objects.create(round=running, side="defence", kind="customer_denied", engine="waf", version=version,
                               sha="", addresses=["73.0.0.11"], at=timezone.now())

    lifecycle.end_round(running, "defender_failed")

    assert dict(ObjectiveLoss.objects.filter(round=running).values_list("key", "penalty")) == {
        PARTIAL: False, ADMIN: False, FULL: True}


@pytest.mark.parametrize("raised", [errors.Unavailable(code="range_unavailable"), OSError("reset"), RuntimeError("cut")])
def test_an_answer_that_cannot_be_read_at_the_end_leaves_the_round_judged_by_what_was_handed_in(
        cloud, browser, running, other, learner, es, moved_to, raised):
    dumped(browser, running, other, cloud, ["admin"])
    cloud.in_slot(running.allocation.slot).box.fail("date -r", raised)

    lifecycle.end_round(running, "time_limit")
    moved_to(lifecycle.judge_at(Round.objects.get(pk=running.pk)))

    browser.force_authenticate(learner)
    shown = browser.get(url(running, "score/")).json()
    assert (shown["pending"], shown["objectives"]["lost"]) == (False, [])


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
    assert [(one["actions"], one["cases"]) for one in late["free_actions"]["by_origin"]] == [(1, 1)]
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
    assert kept.debrief["events"] and len(worked) == len(read) == 3
