from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.db.models.signals import post_delete
from django.utils import timezone

from telemetry.models import Detection
from tests.shape import refused
from tests.training.round.conftest import url
from training.models import Allocation, Mistake, Round, RoundRecord
from training.round import allocation as allocations
from training.round import lifecycle, records, retention

ADMIN = "board-auth-user-admin"


def judged(found: Round, moved_to) -> RoundRecord:
    lifecycle.end_round(found, "ended_by_operator")
    moved_to(lifecycle.judge_at(Round.objects.get(pk=found.pk)))
    return RoundRecord.objects.get(round_number=found.pk)


def test_a_judged_round_leaves_one_record_of_its_own_players_score_and_log_which_outlives_the_round(
        browser, running, beside, learner, other, moved_to, make_user):
    kept = judged(running, moved_to)
    shown = records.log_of(Round.objects.get(pk=running.pk))
    assert records.keep_when_due(Round.objects.get(pk=running.pk)) is None
    assert records.keep_when_due(beside) is None and RoundRecord.objects.count() == 1

    allocations.close_allocation(running.allocation)
    retention.drop([running.allocation_id])
    browser.force_authenticate(learner)
    [line] = browser.get("/api/records/").json()
    record = browser.get(f"/api/records/{kept.pk}/").json()

    assert not Round.objects.filter(pk=running.pk).exists()
    assert (kept.attack_user, kept.defence_user, kept.incomplete) == (other, learner, False)
    assert {name: line[name] for name in ("round_number", "wargame", "problem", "problem_title", "matchup",
                                          "attack_player", "defence_player", "end_reason")} == {
        "round_number": running.pk, "wargame": "w1", "problem": None, "problem_title": None, "matchup": "pvp",
        "attack_player": "opponent", "defence_player": "learner", "end_reason": "ended_by_operator"}
    assert [one["key"] for one in record["score"]["objectives"]["kept"]] == [
        one["key"] for one in running.snapshot["objectives"]] != []
    assert kept.debrief == shown and "round.ended" in [one["kind"] for one in shown["events"]]
    browser.force_authenticate(make_user("stranger"))
    assert browser.get("/api/records/").json() == []
    refused(browser.get(f"/api/records/{kept.pk}/"), 403, "not_a_player")
    refused(browser.get("/api/records/999999/"), 404, "unknown_record")


def test_a_kept_round_s_score_is_answered_from_its_record(browser, running, learner, moved_to, monkeypatch):
    kept = judged(running, moved_to)
    browser.force_authenticate(learner)
    monkeypatch.setattr(lifecycle, "score", lambda *given, **named: pytest.fail("scored again"))

    assert browser.get(url(running, "score/")).json()["objectives"]["kept"] == [
        {"key": one["key"], "name": one["name"]} for one in kept.score["objectives"]["kept"]] != []


@pytest.mark.parametrize("logs", [True, False], ids=["with its logs", "without its logs"])
def test_a_record_answers_all_the_result_page_did_the_mistakes_and_a_judge_without_the_logs_among_it(
        browser, running, learner, moved_to, monkeypatch, settings, logs):
    monkeypatch.setattr(lifecycle, "logs_caught_up", lambda found: logs)
    Mistake.objects.create(round=running, side="defence", engine="waf", version=2, sha="b", at=running.started,
                           kind="customer_denied", addresses=["73.0.0.11"],
                           cases=[{"case": "search", "request": "GET /search/?q=a%2541+%2B%EC%95%94"}])
    lifecycle.end_round(running, "ended_by_operator")
    browser.force_authenticate(learner)
    waiting = browser.get(url(running, "score/")).json()
    moved_to(lifecycle.judge_at(Round.objects.get(pk=running.pk)) + timedelta(seconds=settings.LOGS_WAIT_SECONDS))
    result = browser.get(url(running, "score/")).json()
    kept = RoundRecord.objects.get(round_number=running.pk)

    assert (waiting["pending"], waiting["judged_without_logs"]) == (True, False)
    assert {**browser.get(f"/api/records/{kept.pk}/").json()["score"], "pending": False} == result
    assert result["mistakes"] == waiting["mistakes"] == [{
        "kinds": ["customer_denied", "replay_refused"], "engine": "waf", "at": running.started.isoformat(),
        "addresses": ["73.0.0.11"], "requests": ["GET /search/?q=a%41 +암"]}]
    assert (result["mistakes_allowed"], result["judged_without_logs"]) == (3, not logs)


def test_a_sandbox_round_is_one_record_with_the_learner_on_both_sides_ended_by_hand_not_forfeited(
        browser, allocation, learner, other, moved_to):
    browser.force_authenticate(learner)
    made = browser.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": "sandbox", "players": {"attack": {"open": True}, "defence": {"open": True}}}, format="json").json()
    found = Round.objects.get(pk=made["round"])
    browser.post(url(found, "start/"))
    both = [browser.get(url(found, f"{side}/state/")).json() for side in ("attack", "defence")]
    browser.force_authenticate(other)
    for side in ("attack", "defence"):
        refused(browser.get(url(found, f"{side}/state/")), 403, "not_a_player")
    browser.force_authenticate(learner)
    browser.post(url(found, "end/"))
    moved_to(lifecycle.judge_at(Round.objects.get(pk=found.pk)))

    [line] = browser.get("/api/records/").json()

    assert [one["matchup"] for one in both] == ["sandbox", "sandbox"]
    assert both[1]["mistakes"] == {"counted": True, "allowed": 3, "left": 3, "made": []}
    assert (line["matchup"], line["attack_player"], line["defence_player"]) == ("sandbox", "learner", "learner")
    assert (line["end_reason"], line["ended_by"], line["ended_by_role"]) == ("ended_by_operator", "learner", "opener")


def test_a_learner_lists_their_own_rounds_of_published_problems_and_staff_every_round_latest_end_first(
        browser, learner, staff, problem, make_user):
    ended = timezone.now()

    def kept(number: int, minutes_ago: int | None = None, **given) -> None:
        RoundRecord.objects.create(round_number=number, matchup="pvp", **{"defence_user": learner, **given},
                                   ended=None if minutes_ago is None else ended - timedelta(minutes=minutes_ago))

    kept(1, 5, problem=problem)
    kept(2, 30, attack_user=make_user("rival"))
    kept(3, 10, defence_user=staff)
    kept(4)
    kept(5, 20)

    def listed(**asked) -> list[int]:
        return [line["round_number"] for line in browser.get("/api/records/", asked).json()]

    browser.force_authenticate(staff)
    assert listed() == [1, 3, 5, 2, 4] and listed(problem=problem.pk) == [1] and listed(round=3) == [3]
    assert [listed(limit=2, offset=at) for at in (0, 2, 4, 6)] == [[1, 3], [5, 2], [4], []]
    browser.force_authenticate(learner)
    draft_hidden, draft_by_number = listed(), listed(round=1)
    problem.published = True
    problem.save()
    assert (draft_hidden, draft_by_number) == ([5, 2, 4], [1]) and listed() == [1, 5, 2, 4]
    assert [listed(round=number) for number in (2, 3, 99)] == [[2], [], []]
    assert browser.get("/api/records/", {"limit": 0}).status_code == 400
    assert browser.get("/api/records/", {"offset": -1}).status_code == 400


def test_staff_alone_find_the_rounds_of_a_player_by_part_of_the_name_page_by_page(browser, learner, staff, make_user):
    for number, given in {1: {"attack_user": make_user("Rival-one"), "defence_user": learner},
                          2: {"defence_user": learner}, 3: {"defence_username": "rival-deleted"},
                          4: {"attack_user": learner, "attack_username": "rival-before-its-rename"}}.items():
        RoundRecord.objects.create(round_number=number, matchup="pvp", **given)

    def listed(**asked) -> list[int]:
        return [line["round_number"] for line in browser.get("/api/records/", asked).json()]

    browser.force_authenticate(staff)
    assert listed(player="RIVAL") == [3, 1] and listed(player="learner") == [4, 2, 1] and listed(player="nobody") == []
    assert [listed(player="rival", limit=1, offset=at) for at in (0, 1, 2)] == [[3], [1], []]
    browser.force_authenticate(learner)
    refused(browser.get("/api/records/", {"player": "rival"}), 403, "not_staff", path="player")


def test_a_round_a_player_ended_before_forfeits_were_recorded_reads_as_that_side_s_forfeit(browser, learner, staff,
                                                                                           make_user):
    rival = make_user("rival")
    for number, given in {1: {"end_reason": "ended_by_operator", "ended_by": "learner", "ended_by_role": "opener"},
                          2: {"end_reason": "ended_by_operator", "ended_by": "operator", "ended_by_role": "staff"},
                          3: {"end_reason": "forfeit_attack"}}.items():
        RoundRecord.objects.create(pk=number, round_number=number, matchup="pvp", attack_user=rival,
                                   defence_user=learner, **given)
    browser.force_authenticate(staff)

    listed = {line["round_number"]: (line["end_reason"], line["ended_by"]) for line in browser.get("/api/records/").json()}

    assert listed == {1: ("forfeit_defence", ""), 2: ("ended_by_operator", "operator"), 3: ("forfeit_attack", "")}
    assert browser.get("/api/records/1/").json()["end_reason"] == "forfeit_defence"


OLDEST = {"key": ADMIN, "name": "A", "detected": True, "responded": True, "response_seconds": 4,
          "attributed_marker": None, "penalty": False}
NEWEST = {**OLDEST, "window_actions": 2, "detected_by": "modsecurity", "detected_by_rule": "942100",
          "window_origins": ["5.188.10.10"], "first_action_at": "2026-12-21T13:36:34+00:00",
          "fell_at": "2026-12-21T13:36:41+00:00", "submitted_at": None, "timed_by": "action",
          "responded_by": {"kind": "waf_refused", "at": "2026-12-21T13:36:38+00:00", "ip": "5.188.10.10", "by": None,
                           "version": None, "version_at": None}}


SHOWN = {"key", "name", "attributed_marker", "penalty", "first_action_at", "fell_at", "submitted_at", "timed_by"}
ORIGIN = {"ip": "5.188.10.10", "actions": 3, "refused": 0, "requests": 3}


@pytest.mark.parametrize("lost", [OLDEST, NEWEST], ids=["2026-11", "2026-12"])
def test_a_record_kept_with_a_detection_and_a_response_mark_still_opens_and_shows_neither(browser, learner, lost):
    score = {"objectives": {"lost": [lost], "kept": [{"key": "board-env", "name": "C"}]}, "free_actions": {
        "by_origin": [{**ORIGIN, "alerts": 1, "case_alerts": 0, "all_alerts": 1, "alerted_requests": 1}]}}
    kept = RoundRecord.objects.create(round_number=7, matchup="def_vs_bot", defence_user=learner, score=score,
                                      ended=datetime(2026, 12, 4, 13, 40, 5, tzinfo=UTC), bot={})
    browser.force_authenticate(learner)

    answer = browser.get(f"/api/records/{kept.pk}/")

    assert answer.status_code == 200, answer.content
    assert answer.json()["score"] == {"free_actions": {"by_origin": [ORIGIN]}, "objectives": {
        **score["objectives"], "lost": [{name: value for name, value in lost.items() if name in SHOWN}]}}
    assert RoundRecord.objects.get(pk=kept.pk).score == score


def test_a_record_kept_with_encoded_requests_shows_them_readable_on_the_result_page_too(browser, running, learner,
                                                                                         moved_to):
    kept = judged(running, moved_to)
    kept.score["mistakes"] = [{"kinds": ["replay_refused"], "engine": "waf", "at": "2026-12-24T14:53:00+00:00",
                               "addresses": [], "requests": ["GET /search/?q=%EC%95%94+x"]}]
    kept.save()
    browser.force_authenticate(learner)

    shown = [browser.get(f"/api/records/{kept.pk}/").json()["score"], browser.get(url(running, "score/")).json()]

    assert [one["mistakes"][0]["requests"] for one in shown] == [["GET /search/?q=암 x"]] * 2


def test_a_deleted_account_s_rounds_still_name_it(browser, running, learner, other, staff, moved_to):
    browser.force_authenticate(staff)

    refused(browser.delete(f"/api/staff/users/{other.username}/"), 409, "account_in_play")
    kept = judged(running, moved_to)
    refused(browser.delete(f"/api/staff/users/{learner.username}/"), 409, "account_in_play")
    allocations.close_allocation(running.allocation)
    deleted = [browser.delete(f"/api/staff/users/{user.username}/").status_code for user in (other, learner)]

    [line], record = browser.get("/api/records/").json(), browser.get(f"/api/records/{kept.pk}/").json()
    players = {one["side"]: one["username"] for one in browser.get(url(running)).json()["players"]}
    assert deleted == [204, 204]
    assert [(one["attack_player"], one["defence_player"]) for one in (line, record)] == [("opponent", "learner")] * 2
    assert players == {"attack": "opponent", "defence": "learner"}


def pruned(*argv: str) -> str:
    said = StringIO()
    call_command("prune", *argv, stdout=said)
    return said.getvalue().strip()


def test_only_closed_allocations_past_the_retention_or_listed_by_hand_are_deleted_with_their_rounds(
        cloud, running, beside, learner, other, settings, make_user):
    cloud.slots = 3
    lifecycle.end_round(running, "ended_by_operator")
    returned = allocations.open_allocation(make_user("returned"), "w1")
    for one in (running.allocation, returned):
        allocations.close_allocation(one)
    held, listed = running.allocation_id, (str(running.allocation_id), str(beside.allocation_id))
    since = timedelta(minutes=settings.RETAIN_CLOSED_MINUTES)
    Allocation.objects.filter(pk=held).update(closed=timezone.now() - since + timedelta(minutes=1))
    within_the_retention = pruned()
    named = pruned("--allocations", *listed, "--dry-run")
    before = set(Allocation.objects.values_list("pk", flat=True))
    Allocation.objects.filter(pk=held).update(closed=timezone.now() - since - timedelta(minutes=1))

    def stored_late(sender, instance, **kwargs):
        Detection.objects.create(round_id=instance.pk, detection_id="late", engine="waf", timestamp=timezone.now())

    post_delete.connect(stored_late, sender=Round)
    try:
        by_the_retention = pruned()
    finally:
        post_delete.disconnect(stored_late, sender=Round)

    assert within_the_retention == "pruned 0 closed allocation(s)" and before == {held, beside.allocation_id, returned.pk}
    assert named == f"would prune 1 closed allocation(s): [{held}]"
    assert by_the_retention == "pruned 1 closed allocation(s)" and pruned("--allocations", *listed) == (
        "pruned 0 closed allocation(s)")
    assert [found.pk for found in Round.objects.all()] == [beside.pk] and not Detection.objects.exists()
    [kept] = RoundRecord.objects.all()
    assert (kept.round_number, kept.incomplete, kept.attack_user, kept.defence_user) == (running.pk, True, other, learner)


def test_a_record_is_kept_for_ninety_days(db, learner):
    for number in (1, 2):
        RoundRecord.objects.create(round_number=number, matchup="pvp", defence_user=learner)
    RoundRecord.objects.filter(round_number=1).update(kept=timezone.now() - timedelta(days=91))
    RoundRecord.objects.filter(round_number=2).update(kept=timezone.now() - timedelta(days=89))

    assert records.prune() == 1
    assert list(RoundRecord.objects.values_list("round_number", flat=True)) == [2]
