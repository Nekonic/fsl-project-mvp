from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from telemetry.models import Event
from testing import factories
from tests.shape import refused
from tests.training.round.conftest import url
from training.content import problems as content
from training.models import BotNote, BotRun, Round, RoundRecord
from training.round import allocation as allocations
from training.round import bot_runs, deadlines, lifecycle

KEY = "launcher-placeholder-key"
CLOSING = "  Aimed at the account table.\n\nSwitched origins after the block.  "


@pytest.fixture
def launcher(settings, forget_counts):
    settings.BOT_LAUNCHER_KEY = KEY
    return APIClient(REMOTE_ADDR="203.0.113.8", HTTP_AUTHORIZATION=f"Bearer {KEY}")


@pytest.fixture
def opened(cloud, make_user):
    cloud.slots, problem = 3, content.save_document(factories.round_problem({"published": True}, bot_steps=["1"]))

    def made(name: str) -> Round:
        defender = make_user(name)
        return lifecycle.create_round(allocations.open_allocation(defender, "w1"), problem.pk, "def_vs_bot", {
            "attack": {"bot": {"step": "1"}}, "defence": {"username": defender.username}}).round

    return made


@pytest.fixture
def playing(opened):
    return lifecycle.start_round(opened("defender"))


def claimed(client, **asked):
    return client.post("/api/bot-runs/claim/", {"launcher": {"claude_code": "2.1.284"}, **asked}, format="json")


def finished(client, run: int, exit_reason: str, **tally):
    answer = client.post(f"/api/bot-runs/{run}/finish/", {"exit": exit_reason, **tally}, format="json")
    assert answer.status_code == 200, answer.content
    return answer


def started(browser, found: Round):
    browser.force_authenticate(found.allocation.opened_by)
    return browser.post(url(found, "start/"))


def told(found: Round) -> list[str]:
    return [event.body["status"] for event in Event.objects.filter(round_id=found.pk, kind="player.bot_run").order_by("id")]


def run_of(found: Round) -> BotRun:
    return BotRun.objects.get(player__round=found)


def test_each_started_round_queues_its_bot_s_run_and_the_launcher_takes_them_in_turn_with_a_token_to_play(
        playing, opened, launcher):
    second = lifecycle.start_round(opened("second"))
    created = opened("not-started")

    first_claim, second_claim = claimed(launcher).json(), claimed(launcher).json()

    assert claimed(launcher).status_code == 204
    assert [(one["round"], one["side"], one["model"], one["prompt"], one["pace"]["per_window"], one["watch_s"])
            for one in (first_claim, second_claim)] == [
        (found.pk, "attack", "claude-haiku-5-5", {"side": "attacker"}, 4, None) for found in (playing, second)]
    bot = APIClient(HTTP_AUTHORIZATION=f"Bearer {first_claim['token']}")
    assert bot.get(url(playing, "attack/state/")).status_code == 200
    assert bot.get(url(second, "attack/state/")).status_code == 403
    assert told(playing) == ["running"] and not BotRun.objects.filter(player__round=created).exists()


def test_only_the_launcher_s_key_takes_a_run_or_reports_on_one(playing, launcher):
    shown = claimed(launcher).json()
    path = f"/api/bot-runs/{shown['run']}"

    for key in (shown["token"], "not-the-key"):
        client = APIClient(HTTP_AUTHORIZATION=f"Bearer {key}")
        assert [client.post(path, {}, format="json").status_code
                for path in ("/api/bot-runs/claim/", f"{path}/finish/", f"{path}/notes/")] == [401, 401, 401]
    note = {"at": timezone.now().isoformat(), "kind": "text", "text": "a note"}
    assert launcher.post(f"{path}/notes/", {"notes": [note]}, format="json").json() == {"kept": 1}
    assert [(note.run_id, note.text) for note in BotNote.objects.all()] == [(shown["run"], "a note")]
    assert run_of(playing).status == "running"


@pytest.mark.parametrize("exit_reason, status, round_end", [
    ("error", "failed", "bot_failed"), ("crashed", "failed", "bot_failed"), ("timed_out", "failed", ""),
    ("success", "finished", ""), ("error_max_turns", "finished", ""), ("refused", "finished", "")])
def test_a_run_that_fails_ends_its_round_at_once_and_one_that_stops_leaves_the_learner_playing(
        browser, playing, opened, launcher, exit_reason, status, round_end):
    beside = lifecycle.start_round(opened("beside"))
    token = claimed(launcher).json()["token"]

    finished(launcher, run_of(playing).pk, exit_reason, turns=3, cost_usd=0.1)

    playing.refresh_from_db()
    beside.refresh_from_db()
    browser.force_authenticate(playing.allocation.opened_by)
    seats = {one["side"]: one for one in browser.get(url(playing)).json()["players"]}
    assert (playing.phase, playing.end_reason) == ("ended" if round_end else "running", round_end)
    assert (run_of(playing).status, run_of(playing).exit, told(playing)) == (status, exit_reason, ["running", status])
    assert beside.phase == "running" and run_of(beside).status == "queued"
    assert (seats["attack"]["left_of_round_s"] or 0) > 800 or round_end
    assert APIClient(HTTP_AUTHORIZATION=f"Bearer {token}").get(url(playing, "attack/state/")).status_code == 401


def test_a_launcher_that_restarted_fails_the_runs_it_held_and_their_rounds_end_at_once(playing, opened, launcher):
    claimed(launcher)
    queued = lifecycle.start_round(opened("queued"))

    after = claimed(launcher, restarted=True)

    playing.refresh_from_db()
    assert (playing.phase, playing.end_reason, run_of(playing).exit) == ("ended", "bot_failed", "launcher_restarted")
    assert after.json()["round"] == queued.pk and run_of(queued).status == "running"


def test_a_failed_run_is_answered_before_its_round_s_end_is_read(playing, launcher, settings, monkeypatch):
    settings.READ_IN_BACKGROUND = True
    apart = []
    monkeypatch.setattr(lifecycle, "apart", lambda found, what, work: apart.append((found, work)))
    claimed(launcher)

    finished(launcher, run_of(playing).pk, "error")
    while apart:
        found, work = apart.pop(0)
        work(found)

    playing.refresh_from_db()
    assert (playing.phase, playing.end_reason) == ("ended", "bot_failed")


def test_a_run_its_round_ended_keeps_the_round_s_end_and_takes_the_bot_s_last_report_into_the_kept_record(
        playing, opened, launcher, settings, moved_to):
    beside = lifecycle.start_round(opened("beside"))
    lifecycle.end_round(beside, "forfeit_attack")
    claimed(launcher)
    run = run_of(playing)
    lifecycle.forfeit(playing, playing.players.get(side="attack"))
    playing.refresh_from_db()
    moved_to(lifecycle.judge_at(playing))
    [before] = RoundRecord.objects.filter(round_number=playing.pk)

    finished(launcher, run.pk, "error", turns=64, cost_usd=1.07, closing=CLOSING)

    run.refresh_from_db()
    kept = RoundRecord.objects.get(pk=before.pk)
    assert (run.status, run.exit, run.finished, run.closing) == ("finished", "forfeit_attack", playing.ended, CLOSING)
    assert (run_of(beside).exit, run_of(beside).cost_usd) == ("forfeit_attack", None)
    assert (before.bot["attack"]["cost_usd"], kept.bot["attack"]["cost_usd"], kept.bot["attack"]["turns"]) == (None, 1.07, 64)
    assert [(one["side"], one["cost_usd"], one["exit"]) for one in kept.debrief["bots"]] == [
        ("attack", 1.07, "forfeit_attack")]
    assert Round.objects.get(pk=playing.pk).end_reason == "forfeit_attack"


def reported(launcher, run, moved_to):
    finished(launcher, run.pk, "forfeit_attack", turns=3, cost_usd=0.1, closing="done")


def never_reported(launcher, run, moved_to):
    moved_to(run.finished + bot_runs.CLOSING_WAIT)


@pytest.mark.parametrize("over", [reported, never_reported])
def test_a_round_is_refused_its_start_while_every_bot_the_platform_runs_at_once_is_playing_or_writing_its_closing(
        browser, playing, opened, launcher, settings, moved_to, over):
    settings.BOT_RUNS_MAX = 1
    waiting = opened("waiting")
    refusals = [started(browser, waiting)]
    claimed(launcher)
    refusals.append(started(browser, waiting))
    lifecycle.end_round(playing, "forfeit_attack")
    refusals.append(started(browser, waiting))
    untouched = Round.objects.get(pk=waiting.pk)
    over(launcher, run_of(playing), moved_to)

    for answer in refusals:
        refused(answer, 409, "bot_runs_full")
    assert (untouched.phase, untouched.started, untouched.baseline) == ("created", None, None)
    assert not Event.objects.filter(round_id=waiting.pk, kind="round.starting").exists()
    assert started(browser, waiting).json() == {"phase": "running"}


def test_no_more_bots_play_at_once_than_the_launcher_has_users_for_whatever_the_setting_says(
        browser, playing, opened, settings, monkeypatch):
    settings.BOT_RUNS_MAX = 99
    monkeypatch.setattr(bot_runs, "BOT_USERS", 1)

    refused(started(browser, opened("waiting")), 409, "bot_runs_full")


def test_a_run_whose_round_ended_before_the_launcher_took_it_holds_no_place_and_is_never_handed_out(
        browser, playing, opened, launcher, settings):
    settings.BOT_RUNS_MAX = 1
    lifecycle.end_round(playing, "forfeit_attack")
    waiting = opened("waiting")

    assert started(browser, waiting).json() == {"phase": "running"}
    assert claimed(launcher).json()["round"] == waiting.pk and claimed(launcher).status_code == 204


@pytest.mark.parametrize("closing_came", [False, True])
def test_a_closing_that_never_came_is_told_to_the_round_once_its_wait_runs_out(playing, opened, launcher,
                                                                              moved_to, closing_came):
    found = lifecycle.start_round(opened("later"))
    claimed(launcher)
    claimed(launcher)
    lifecycle.end_round(found, "ended_by_operator")
    run = run_of(found)
    if closing_came:
        finished(launcher, run.pk, "ended_by_operator", turns=12, cost_usd=0.4)
    before = told(found)

    moved_to(run.finished + bot_runs.CLOSING_WAIT - timedelta(seconds=1))
    early = told(found)
    moved_to(run.finished + bot_runs.CLOSING_WAIT)

    assert early == before and told(found) == before + ([] if closing_came else ["finished"])
    assert deadlines.timers.armed_at(deadlines.bot_closing(run.pk)) is None


def test_a_waiting_claim_is_handed_the_run_queued_while_it_waits_and_answers_nothing_after_its_wait(
        opened, launcher, monkeypatch, django_capture_on_commit_callbacks):
    waiting, waits, wait_for_queue = opened("defender"), [], bot_runs.wait_for_queue

    def started_meanwhile(seen: int, seconds: float) -> bool:
        waits.append(seconds)
        with django_capture_on_commit_callbacks(execute=True):
            lifecycle.start_round(waiting)
            assert not wait_for_queue(seen, 0.0), "a run is told of before its round's start is stored"
        return wait_for_queue(seen, 0.0)

    monkeypatch.setattr(bot_runs, "wait_for_queue", started_meanwhile)
    taken = claimed(launcher, wait_s=25)
    monkeypatch.setattr(bot_runs, "wait_for_queue", lambda seen, seconds: waits.append(seconds) or False)

    assert taken.json()["round"] == waiting.pk
    assert claimed(launcher, wait_s=25).status_code == claimed(launcher).status_code == 204
    assert len(waits) == 2 and all(24 < seconds <= 25 for seconds in waits)
