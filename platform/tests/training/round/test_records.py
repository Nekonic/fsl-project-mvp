from datetime import UTC, datetime, timedelta

import pytest
from django.db.models.signals import post_delete
from django.utils import timezone
from rest_framework.renderers import JSONRenderer
from rest_framework.test import APIClient

from tests.shape import refused
from tests.training.round.conftest import bot_round, pvp
from telemetry.models import Detection
from training.models import BotRun, Round, RoundRecord
from training.round import player_tokens
from training.round import allocation as allocations
from training.round import lifecycle as service
from training.round import records, retention

KEY = "launcher-placeholder-key"


@pytest.fixture
def launcher(settings, forget_counts):
    settings.BOT_LAUNCHER_KEY = KEY
    return APIClient(REMOTE_ADDR="203.0.113.8", HTTP_AUTHORIZATION=f"Bearer {KEY}")


def test_a_record_is_written_once_judged_and_the_runs_finished_and_survives_prune(
        as_learner, allocation, bot_problem, learner, launcher, settings, make_user):
    settings.JUDGE_AFTER_SECONDS = 0
    found = service.start_round(Round.objects.get(pk=bot_round(as_learner, allocation, bot_problem, learner,
                                                               {"step": "1"}).json()["round"]))
    run = launcher.post("/api/bot-runs/claim/", {}, format="json").json()["run"]
    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "success", "cost_usd": 0.4, "turns": 12,
                                                   "closing": "계정 덤프를 노렸습니다"}, format="json")

    assert records.keep_when_due(Round.objects.get(pk=found.pk)) is None
    service.end_round(found, "ended_by_operator")
    found.refresh_from_db()
    service.judge_late(found)
    records.keep_when_due(Round.objects.get(pk=found.pk))
    kept = RoundRecord.objects.get(round_number=found.pk)
    assert not kept.incomplete and kept.bot["attack"]["exit"] == "success" and kept.defence_user == learner
    assert "debrief" not in as_learner.get(f"/api/records/{kept.pk}/").json()

    allocations.close_allocation(allocation)
    settings.RETAIN_CLOSED_MINUTES = 0
    retention.prune(timezone.now() + timedelta(minutes=1))

    assert not Round.objects.filter(pk=found.pk).exists()
    assert as_learner.get(f"/api/records/{kept.pk}/").status_code == 200
    as_learner.force_authenticate(make_user("stranger"))
    assert as_learner.get(f"/api/records/{kept.pk}/").status_code == 403


def test_ending_the_round_ends_its_running_bot_and_the_bot_s_late_report_still_fills_in_its_cost(
        as_learner, allocation, bot_problem, learner, launcher, settings):
    settings.JUDGE_AFTER_SECONDS = 0
    found = service.start_round(Round.objects.get(pk=bot_round(as_learner, allocation, bot_problem, learner,
                                                               {"step": "1"}).json()["round"]))
    run = launcher.post("/api/bot-runs/claim/", {}, format="json").json()["run"]

    service.end_round(found, "ended_by_operator")
    found.refresh_from_db()
    ended = BotRun.objects.get(pk=run)
    assert (ended.status, ended.exit, ended.finished) == ("finished", "ended_by_operator", found.ended)
    assert player_tokens.token_usable(ended.player, found.ended), "the bot reads the ended round and its score"
    service.judge_late(found)
    assert records.keep_when_due(Round.objects.get(pk=found.pk)) is not None

    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "timed_out", "cost_usd": 0.4, "turns": 12,
                                                   "closing": "계정 덤프를 노림"}, format="json")
    reported = BotRun.objects.get(pk=run)
    kept = RoundRecord.objects.get(round_number=found.pk)
    assert (reported.exit, reported.cost_usd, reported.turns, reported.finished) == ("ended_by_operator", 0.4, 12,
                                                                                    found.ended)
    assert (kept.bot["attack"]["exit"], kept.bot["attack"]["cost_usd"]) == ("ended_by_operator", 0.4)


def test_records_older_than_90_days_are_pruned(learner):
    score = {"objectives": {"lost": [], "kept": []}}
    RoundRecord.objects.create(round_number=1, matchup="def_vs_bot", score=score, defence_user=learner)
    RoundRecord.objects.create(round_number=2, matchup="def_vs_bot", score=score, defence_user=learner)
    RoundRecord.objects.filter(round_number=1).update(kept=timezone.now() - timedelta(days=91))

    assert records.prune() == 1

    assert list(RoundRecord.objects.values_list("round_number", flat=True)) == [2]


def test_stored_snapshots_scores_and_debriefs_lose_the_objectives_difficulty_and_sum(learner):
    from importlib import import_module

    from django.apps import apps

    from tests import rounds

    found = rounds.opened(rounds.problem())
    snapshot = {**found.snapshot, "objectives": [{**one, "difficulty": 2} for one in found.snapshot["objectives"]]}
    Round.objects.filter(pk=found.pk).update(snapshot=snapshot)
    stored = {"objectives": {"lost": [{"key": "a", "name": "A", "difficulty": 4, "detected": True}],
                             "kept": [{"key": "b", "name": "B", "difficulty": 5}], "weighted": 4},
              "free_actions": {"by_origin": []}}
    record = RoundRecord.objects.create(round_number=found.pk, matchup="def_vs_bot", score=stored,
                                        debrief={"score": stored, "timeline": []}, defence_user=learner)

    import_module("training.migrations.0022_objective_difficulty_removed").drop_difficulty_keys(apps, None)

    left = {"objectives": {"lost": [{"key": "a", "name": "A", "detected": True}], "kept": [{"key": "b", "name": "B"}]},
            "free_actions": {"by_origin": []}}
    record.refresh_from_db()
    kept_objectives = Round.objects.get(pk=found.pk).snapshot["objectives"]
    assert (record.score, record.debrief) == (left, {"score": left, "timeline": []})
    assert kept_objectives and not any("difficulty" in one for one in kept_objectives)


def test_a_pvp_record_names_its_wargame_and_no_problem(as_learner, allocation, learner, other):
    found = service.start_round(pvp(allocation, other, learner))
    service.end_round(found, "ended_by_operator")
    kept = records.keep(Round.objects.get(pk=found.pk))

    [line] = as_learner.get("/api/records/").json()
    assert kept.problem is None and (line["wargame"], line["problem"], line["problem_title"]) == ("w1", None, None)


def test_the_score_of_a_kept_round_is_read_from_its_record_without_scoring_the_alerts_again(
        as_learner, allocation, learner, other, monkeypatch):
    found = service.start_round(pvp(allocation, other, learner))
    service.end_round(found, "ended_by_operator")
    kept = records.keep(Round.objects.get(pk=found.pk))
    monkeypatch.setattr(service, "score", lambda *given, **named: pytest.fail("scored again"))

    shown = as_learner.get(f"/api/rounds/{found.pk}/score/").json()

    assert shown["objectives"]["lost"] == kept.score["objectives"]["lost"] == []
    assert shown["objectives"]["kept"] == [{"key": one["key"], "name": one["name"]}
                                           for one in kept.score["objectives"]["kept"]] != []


def test_a_record_kept_with_no_score_gives_no_kept_score_and_asks_django_for_no_json_null(allocation, learner, other):
    import warnings

    found = service.start_round(pvp(allocation, other, learner))
    service.end_round(found, "ended_by_operator")
    kept = records.keep(Round.objects.get(pk=found.pk))
    RoundRecord.objects.filter(pk=kept.pk).update(score=None)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert records.kept_score(found) is None
    RoundRecord.objects.filter(pk=kept.pk).update(score={"objectives": {"lost": [], "kept": []}})
    assert records.kept_score(found) == {"objectives": {"lost": [], "kept": []}}


def test_a_record_kept_before_the_missed_reasons_went_shows_its_marks_without_them(
        as_learner, allocation, learner, other, monkeypatch):
    found = service.start_round(pvp(allocation, other, learner))
    service.end_round(found, "ended_by_operator")
    kept = records.keep(Round.objects.get(pk=found.pk))
    lost = {"key": "board-auth-user-admin", "name": "A", "detected": True, "responded": False,
            "response_seconds": None, "attributed_marker": None, "penalty": False, "window_origins": ["5.188.10.10"],
            "missed": [{"why": "version_after_loss", "at": "2026-12-04T13:36:40+00:00", "ip": None, "version": 2,
                        "by": None}]}
    RoundRecord.objects.filter(pk=kept.pk).update(score={**kept.score, "objectives": {
        **kept.score["objectives"], "lost": [lost]}})
    monkeypatch.setattr(service, "score", lambda *given, **named: pytest.fail("scored again"))

    answered = as_learner.get(f"/api/rounds/{found.pk}/score/")

    assert answered.status_code == 200, answered.content
    [shown] = answered.json()["objectives"]["lost"]
    assert (shown["key"], shown["detected"], shown["responded"], shown["window_origins"]) == (
        "board-auth-user-admin", True, False, ["5.188.10.10"])
    assert "missed" not in shown
    assert RoundRecord.objects.get(pk=kept.pk).score["objectives"]["lost"][0]["missed"][0]["why"] == "version_after_loss"


STORED_SCORE = {
    "objectives": {
        "lost": [{"key": "board-auth-user-admin", "name": "A", "detected": True, "responded": True,
                  "response_seconds": 4, "attributed_marker": None, "penalty": False,
                  "window_origins": ["5.188.10.10"],
                  "responded_by": {"kind": "waf_version", "at": "2026-12-04T13:36:38+00:00", "ip": None,
                                   "by": None, "version": 2},
                  "missed": [{"why": "version_after_loss", "at": "2026-12-04T13:36:40+00:00", "ip": None,
                              "version": 3, "by": None}],
                  "first_action_at": "2026-12-04T13:36:34+00:00", "fell_at": "2026-12-04T13:36:41+00:00",
                  "submitted_at": None, "timed_by": "action"}],
        "kept": [{"key": "board-db-dump", "name": "B"}],
        "weighted": 4,
    },
    "free_actions": {"by_origin": [{"ip": "5.188.10.10", "actions": 3, "alerts": 1, "refused": 0, "spent_at": None,
                                    "spent_by": None}]},
}
STORED_BOT = {"attack": {"exit": "closed", "status": "finished", "cost_usd": 0.42, "turns": 17, "refusals": 0,
                         "model": "claude-haiku-5-5"}}


def test_a_stored_record_reads_back_byte_for_byte_as_it_was_kept_whatever_shape_its_score_was_kept_in(
        as_learner, learner):
    kept = RoundRecord.objects.create(
        pk=4242, round_number=4242, wargame_id="w1", matchup="def_vs_bot", defence_user=learner,
        steps={"attack": "2"}, started=datetime(2026, 12, 4, 13, 30, tzinfo=UTC),
        ended=datetime(2026, 12, 4, 13, 40, 5, tzinfo=UTC), end_reason="time_limit", score=STORED_SCORE,
        bot=STORED_BOT)
    kept.refresh_from_db()

    answered = as_learner.get("/api/records/4242/")

    assert (kept.score, kept.bot) == (STORED_SCORE, STORED_BOT)
    assert answered.status_code == 200, answered.content
    assert answered.content == JSONRenderer().render({
        "record": 4242, "round_number": 4242, "wargame": "w1", "problem": None, "problem_title": None,
        "matchup": "def_vs_bot", "attack_player": None, "defence_player": learner.username,
        "steps": {"attack": "2"}, "started": "2026-12-04T13:30:00Z", "ended": "2026-12-04T13:40:05Z",
        "end_reason": "time_limit", "ended_by": "", "ended_by_role": "", "incomplete": False,
        "score": kept.score, "bot": kept.bot})


def test_the_record_list_leaves_the_kept_score_and_debrief_unread(allocation, learner, other):
    found = service.start_round(pvp(allocation, other, learner))
    service.end_round(found, "ended_by_operator")
    records.keep(Round.objects.get(pk=found.pk))

    [line] = records.listed_for(learner)

    assert {"score", "debrief", "bot"} <= line.get_deferred_fields()


def test_a_detection_stored_while_its_round_is_deleted_goes_with_it(allocation, learner, other):
    found = service.start_round(pvp(allocation, other, learner))
    service.end_round(found, "ended_by_operator")
    allocations.close_allocation(allocation)

    def stored_late(sender, instance, **kwargs):
        Detection.objects.create(round_id=instance.pk, detection_id="late", engine="waf", timestamp=timezone.now())

    post_delete.connect(stored_late, sender=Round)
    try:
        retention.drop([allocation.pk])
    finally:
        post_delete.disconnect(stored_late, sender=Round)

    assert not Round.objects.filter(pk=found.pk).exists()
    assert not Detection.objects.filter(round_id=found.pk).exists()


def test_the_records_list_holds_only_the_learner_s_own_rounds_of_published_problems_and_every_round_for_staff(
        as_learner, learner, staff, problem, make_user):
    RoundRecord.objects.create(round_number=1, matchup="def_vs_bot", problem=problem, defence_user=learner)
    RoundRecord.objects.create(round_number=2, matchup="pvp", defence_user=learner,
                               attack_user=make_user("rival"))
    RoundRecord.objects.create(round_number=3, matchup="pvp", defence_user=staff)

    assert [line["round_number"] for line in as_learner.get("/api/records/").json()] == [2]
    as_learner.force_authenticate(staff)
    every = as_learner.get("/api/records/").json()
    assert [line["round_number"] for line in every] == [3, 2, 1], "review r30 A1: staff saw only the admin's own rounds"
    assert [(line["attack_player"], line["defence_player"]) for line in every] == [
        (None, "operator"), ("rival", "learner"), (None, "learner")]
    problem.published = True
    problem.save()
    as_learner.force_authenticate(learner)
    assert [line["round_number"] for line in as_learner.get("/api/records/").json()] == [2, 1]


def test_the_home_page_asks_for_only_the_latest_few_records(as_learner, learner):
    for number in (4, 9, 7):
        RoundRecord.objects.create(round_number=number, matchup="pvp", defence_user=learner)

    latest = as_learner.get("/api/records/", {"limit": 2})

    assert [line["round_number"] for line in latest.json()] == [9, 7]
    assert as_learner.get("/api/records/", {"limit": 0}).status_code == 400


def test_the_records_list_reads_page_by_page_latest_end_first(as_learner, learner):
    ended = timezone.now()
    for number, minutes_ago in ((1, 5), (2, 30), (3, 10), (4, None), (5, 20)):
        RoundRecord.objects.create(round_number=number, matchup="pvp", defence_user=learner,
                                   ended=None if minutes_ago is None else ended - timedelta(minutes=minutes_ago))

    pages = [[line["round_number"] for line in as_learner.get("/api/records/", {"limit": 2, "offset": at}).json()]
             for at in (0, 2, 4, 6)]

    assert pages == [[1, 3], [5, 2], [4], []]
    assert as_learner.get("/api/records/", {"offset": -1}).status_code == 400


def test_a_round_a_player_ended_from_the_console_before_forfeits_had_their_own_reason_reads_as_that_side_s_forfeit(
        as_learner, learner, staff, make_user):
    rival = make_user("rival")
    RoundRecord.objects.create(round_number=941, matchup="pvp", attack_user=rival, defence_user=learner,
                               end_reason="ended_by_operator", ended_by="learner", ended_by_role="opener")
    RoundRecord.objects.create(round_number=1010, matchup="pvp", attack_user=rival, defence_user=learner,
                               end_reason="forfeit_attack")
    RoundRecord.objects.create(round_number=900, matchup="pvp", attack_user=rival, defence_user=learner,
                               end_reason="ended_by_operator", ended_by="operator", ended_by_role="staff")
    as_learner.force_authenticate(staff)

    listed = {line["round_number"]: (line["end_reason"], line["ended_by"], line["ended_by_role"])
              for line in as_learner.get("/api/records/").json()}
    record = as_learner.get(f"/api/records/{RoundRecord.objects.get(round_number=941).pk}/").json()

    assert listed == {941: ("forfeit_defence", "", ""), 1010: ("forfeit_attack", "", ""),
                      900: ("ended_by_operator", "operator", "staff")}, (
        "review r34 C1: the staff records showed one forfeit as ○○ 님이 중간에 끝냄 and another as 공격 기권")
    assert (record["end_reason"], record["ended_by"]) == ("forfeit_defence", "")


def test_a_deleted_account_s_ended_round_still_names_it_on_the_records_the_record_and_the_round(
        allocation, learner, other, staff):
    desk = APIClient(REMOTE_ADDR="203.0.113.9")
    desk.force_authenticate(staff)
    found = service.start_round(pvp(allocation, other, learner))

    refused(desk.delete(f"/api/staff/users/{other.username}/"), 409, "account_in_play")
    service.end_round(found, "ended_by_operator")
    refused(desk.delete(f"/api/staff/users/{learner.username}/"), 409, "account_in_play")
    allocations.close_allocation(allocation)
    kept = records.keep(Round.objects.get(pk=found.pk))
    deleted = [desk.delete(f"/api/staff/users/{username}/").status_code for username in (other.username,
                                                                                          learner.username)]

    assert deleted == [204, 204], "user-orders #128: a played account could not be deleted"
    [line] = desk.get("/api/records/").json()
    record = desk.get(f"/api/records/{kept.pk}/").json()
    players = {player["side"]: player["username"] for player in desk.get(f"/api/rounds/{found.pk}/").json()["players"]}
    assert (line["attack_player"], line["defence_player"]) == ("opponent", "learner")
    assert (record["attack_player"], record["defence_player"]) == ("opponent", "learner")
    assert players == {"attack": "opponent", "defence": "learner"}
