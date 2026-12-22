import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from tests.shape import refused
from tests.training.round.conftest import bot_round, pvp, url
from training.models import BotRun, Player, Round
from telemetry.models import Event
from training.round import allocation as allocations
from training.round import bot_runs
from training.round import lifecycle as service
from training.round.serializers import PlayerLine

KEY = "launcher-placeholder-key"


@pytest.fixture
def launcher(settings, forget_counts):
    settings.BOT_LAUNCHER_KEY = KEY
    return APIClient(REMOTE_ADDR="203.0.113.8")


def claim(client, key=KEY):
    return client.post("/api/bot-runs/claim/", {"launcher": {"claude_code": "2.1.284"}}, format="json",
                       HTTP_AUTHORIZATION=f"Bearer {key}")


@pytest.fixture
def started(as_learner, allocation, bot_problem, learner):
    found = Round.objects.get(pk=bot_round(as_learner, allocation, bot_problem, learner,
                                           {"step": "1"}).json()["round"])
    return service.start_round(found)


def test_starting_a_round_queues_one_run_per_bot_seat_and_a_claim_hands_the_token_once(started, launcher):
    assert list(BotRun.objects.values_list("player__side", "status", "model")) == [
        ("attack", "queued", "claude-haiku-5-5")]

    first = claim(launcher)
    second = claim(launcher)

    assert first.status_code == 200, first.content
    shown = first.json()
    assert (shown["round"], shown["side"], shown["model"], shown["pace"]["per_window"]) == (started.pk, "attack",
                                                                                           "claude-haiku-5-5", 4)
    assert shown["prompt"] == {"side": "attacker"}
    assert shown["watch_s"] is None
    assert second.status_code == 204
    launcher.credentials(HTTP_AUTHORIZATION=f"Bearer {shown['token']}")
    assert launcher.get(url(started, "attack/state/")).status_code == 200


def test_a_player_token_cannot_claim(started, launcher):
    token = claim(launcher).json()["token"]
    run = BotRun.objects.get()

    refused = [claim(launcher, token).status_code,
               launcher.post(f"/api/bot-runs/{run.pk}/finish/", {"exit": "success"}, format="json",
                             HTTP_AUTHORIZATION=f"Bearer {token}").status_code,
               launcher.post(f"/api/bot-runs/{run.pk}/notes/", {"notes": []}, format="json",
                             HTTP_AUTHORIZATION=f"Bearer {token}").status_code]

    assert refused == [401, 401, 401]
    assert BotRun.objects.get().status == "running"


def test_the_server_treats_a_bot_seat_as_a_human_seat(started, launcher, allocation, make_user):
    token = claim(launcher).json()["token"]
    as_bot = [launcher.get(url(started, rest), HTTP_AUTHORIZATION=f"Bearer {token}")
              for rest in ("attack/state/", "attack/cases/", "defence/state/")]
    service.end_round(started, "ended_by_operator")
    attacker = make_user("human-attacker")
    human_round = service.start_round(pvp(allocation, attacker, make_user("human-defender")))
    launcher.force_authenticate(attacker)
    as_human = [launcher.get(url(human_round, rest)) for rest in ("attack/state/", "attack/cases/", "defence/state/")]

    assert [answer.status_code for answer in as_bot] == [answer.status_code for answer in as_human] == [200, 200, 403]
    assert [sorted(answer.json()) for answer in as_bot[:1]] == [sorted(answer.json()) for answer in as_human[:1]]
    assert len(as_bot[1].json()) == len(as_human[1].json())


def test_a_run_that_finished_with_an_error_is_failed(started, launcher):
    run = claim(launcher).json()["run"]

    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "error"}, format="json",
                  HTTP_AUTHORIZATION=f"Bearer {KEY}")

    assert [(one.status, one.exit) for one in bot_runs.runs_of(started)] == [("failed", "error")]


def finish(client, run, exit_reason, **tally):
    return client.post(f"/api/bot-runs/{run}/finish/", {"exit": exit_reason, **tally}, format="json",
                       HTTP_AUTHORIZATION=f"Bearer {KEY}")


@pytest.mark.parametrize("exit_reason", ["error", "crashed"])
def test_a_run_that_failed_while_its_round_ran_ends_the_round_at_once_as_its_bot_failed(started, launcher,
                                                                                        exit_reason):
    run = claim(launcher).json()["run"]

    answer = finish(launcher, run, exit_reason, turns=1, cost_usd=0.0)

    started.refresh_from_db()
    assert answer.status_code == 200, answer.content
    assert (started.phase, started.end_reason) == ("ended", "bot_failed"), (
        "rounds 2007 and 2008: the bots' token was revoked, every turn failed, and the learner played on against no one")
    assert [(one.status, one.exit) for one in bot_runs.runs_of(started)] == [("failed", exit_reason)]


def test_a_launcher_restart_that_fails_the_run_it_held_ends_that_round_at_once_as_its_bot_failed(started, launcher):
    claim(launcher)

    launcher.post("/api/bot-runs/claim/", {"restarted": True, "wait_s": 0}, format="json",
                  HTTP_AUTHORIZATION=f"Bearer {KEY}")

    started.refresh_from_db()
    assert (started.phase, started.end_reason) == ("ended", "bot_failed")
    assert [(one.status, one.exit) for one in bot_runs.runs_of(started)] == [("failed", "launcher_restarted")]


def test_a_failed_run_with_the_reads_in_the_background_answers_at_once_and_its_round_still_ends_as_its_bot_failed(
        started, launcher, settings, monkeypatch):
    settings.READ_IN_BACKGROUND = True
    apart = []
    monkeypatch.setattr(service, "apart", lambda found, what, work: apart.append((found, work)))
    run = claim(launcher).json()["run"]

    answer = finish(launcher, run, "error", turns=1, cost_usd=0.0)
    for found, work in apart:
        work(found)

    started.refresh_from_db()
    assert answer.status_code == 200, answer.content
    assert len(apart) == 1 and (started.phase, started.end_reason) == ("ended", "bot_failed")


@pytest.mark.parametrize("exit_reason", ["success", "error_max_turns", "error_max_budget_usd", "refused",
                                         "timed_out"])
def test_a_run_that_finished_on_its_own_while_its_round_ran_leaves_the_round_running(started, launcher, exit_reason):
    run = claim(launcher).json()["run"]

    finish(launcher, run, exit_reason, turns=3, cost_usd=0.1)

    started.refresh_from_db()
    assert (started.phase, started.end_reason) == ("running", "")


def test_a_run_that_fails_after_its_round_ended_leaves_the_round_its_own_end_reason(started, launcher):
    run = claim(launcher).json()["run"]
    service.end_round(started, "time_limit")

    finish(launcher, run, "error", turns=61, cost_usd=0.0)

    started.refresh_from_db()
    assert started.end_reason == "time_limit"
    assert [(one.status, one.exit, one.turns) for one in bot_runs.runs_of(started)] == [("finished", "time_limit", 61)]


def test_a_run_that_stopped_while_its_round_ran_on_says_how_much_of_the_round_was_left(started, launcher):
    run = claim(launcher).json()["run"]

    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "success"}, format="json",
                  HTTP_AUTHORIZATION=f"Bearer {KEY}")

    [finished] = bot_runs.runs_of(started)
    left = (started.ends_at - finished.finished).total_seconds()
    [player] = PlayerLine(started.players.filter(client="bot"), many=True).data
    assert finished.status == "finished" and bot_runs.left_of_round(finished, started) == int(left) > 60
    assert player["left_of_round_s"] == int(left)


def test_a_bot_that_forfeits_its_round_ends_with_the_round_s_own_end_reason(started, launcher):
    claim(launcher)
    bot = started.players.get(client="bot")

    service.forfeit(started, bot)

    assert [one.exit for one in bot_runs.runs_of(started)] == ["forfeit_attack"]


def test_a_bot_whose_round_ended_is_writing_its_closing_until_the_launcher_reports_it(started, launcher):
    run = claim(launcher).json()["run"]
    service.end_round(started, "forfeit_attack")

    waiting = bot_runs.writing(BotRun.objects.get(pk=run), timezone.now())
    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "forfeit_attack", "turns": 64, "cost_usd": 1.07,
                                                   "closing": "포기함"},
                  format="json", HTTP_AUTHORIZATION=f"Bearer {KEY}")
    written = BotRun.objects.get(pk=run)

    assert waiting is True
    assert (bot_runs.writing(written, timezone.now()), written.turns, written.cost_usd) == (False, 64, 1.07)


CLOSING = "  Aimed at the account table through the search parameter.\n\nSwitched origins after the block.  "


@pytest.mark.parametrize("round_ended_first", [False, True])
def test_a_finish_keeps_the_bot_s_closing_in_the_store_as_it_came(started, launcher, round_ended_first):
    run = claim(launcher).json()["run"]
    if round_ended_first:
        service.end_round(started, "forfeit_attack")

    answer = launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "forfeit_attack", "turns": 3, "cost_usd": 0.1,
                                                            "closing": CLOSING},
                           format="json", HTTP_AUTHORIZATION=f"Bearer {KEY}")

    assert answer.status_code < 300, answer.content
    assert BotRun.objects.get(pk=run).closing == CLOSING


def test_a_bot_that_never_reports_its_closing_stops_being_shown_as_writing(started, launcher):
    claim(launcher)
    service.end_round(started, "forfeit_attack")
    BotRun.objects.update(finished=started.ended - bot_runs.CLOSING_WAIT)

    [run] = bot_runs.runs_of(started)

    assert bot_runs.writing(run, timezone.now()) is False
    assert bot_runs.closing_missed(run, timezone.now()) is True


def second_bot_round(cloud, problem, make_user):
    cloud.slots = 3
    defender = make_user("second-defender")
    held = allocations.open_allocation(defender, "w1")
    made = service.create_round(held, problem.pk, "def_vs_bot",
                                {"attack": {"bot": {"step": "1"}}, "defence": {"username": defender.username}}).round
    client = APIClient()
    client.force_authenticate(defender)
    return made, client


def test_a_bot_round_is_refused_at_its_start_while_every_bot_run_at_once_is_held(
        started, cloud, bot_problem, make_user, settings):
    settings.BOT_RUNS_MAX = 1
    waiting, client = second_bot_round(cloud, bot_problem, make_user)

    answer = client.post(url(waiting, "start/"))
    waiting.refresh_from_db()

    refused(answer, 409, "bot_runs_full")
    assert (waiting.phase, waiting.started, waiting.ends_at, waiting.baseline) == ("created", None, None, None)
    assert not BotRun.objects.filter(player__round=waiting).exists()
    assert not Event.objects.filter(round_id=waiting.pk, kind="round.starting").exists()


def test_a_bot_round_under_the_bot_runs_at_once_starts_and_queues_its_run(started, cloud, bot_problem, make_user, settings):
    settings.BOT_RUNS_MAX = 2
    waiting, client = second_bot_round(cloud, bot_problem, make_user)

    answer = client.post(url(waiting, "start/"))

    assert answer.json() == {"phase": "running"}
    assert BotRun.objects.filter(status="queued").count() == 2


def test_a_bot_still_writing_its_closing_holds_its_run_until_the_launcher_reports_it(
        started, cloud, launcher, bot_problem, make_user, settings):
    settings.BOT_RUNS_MAX = 1
    run = claim(launcher).json()["run"]
    service.end_round(started, "forfeit_attack")
    waiting, client = second_bot_round(cloud, bot_problem, make_user)

    while_writing = client.post(url(waiting, "start/"))
    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "forfeit_attack", "turns": 3, "cost_usd": 0.1,
                                                   "closing": "done"}, format="json",
                  HTTP_AUTHORIZATION=f"Bearer {KEY}")
    after_it = client.post(url(waiting, "start/"))

    refused(while_writing, 409, "bot_runs_full")
    assert after_it.json() == {"phase": "running"}


def test_a_run_its_round_ended_before_the_launcher_took_it_holds_no_run(
        started, cloud, bot_problem, make_user, settings):
    settings.BOT_RUNS_MAX = 1
    service.end_round(started, "forfeit_attack")
    waiting, client = second_bot_round(cloud, bot_problem, make_user)

    answer = client.post(url(waiting, "start/"))

    assert answer.json() == {"phase": "running"}


def test_the_bot_runs_at_once_follow_the_launcher_s_bounds(settings):
    held = []
    for asked in (0, -1, 1, 5, 8, 10):
        settings.BOT_RUNS_MAX = asked
        held.append(bot_runs.runs_at_once())

    assert held == [2, 2, 1, 5, 8, 8]


def waited_claim(client, wait_s, key=KEY):
    return client.post("/api/bot-runs/claim/", {"launcher": {}, "wait_s": wait_s}, format="json",
                       HTTP_AUTHORIZATION=f"Bearer {key}")


def test_a_claim_with_nothing_queued_waits_its_wait_then_answers_no_content(launcher, db, monkeypatch):
    waited = []
    monkeypatch.setattr(bot_runs, "wait_for_queue", lambda seen, seconds: waited.append(seconds) or False)

    answer = waited_claim(launcher, 25)

    assert answer.status_code == 204 and len(waited) == 1 and 24 < waited[0] <= 25
    assert waited_claim(launcher, 56).status_code == 400 and claim(launcher).status_code == 204


def test_a_waiting_claim_takes_the_run_queued_while_it_waits(started, launcher, monkeypatch):
    BotRun.objects.update(status="finished")
    queued = []

    def queue_while_waiting(seen, seconds):
        BotRun.objects.create(player=Player.objects.get(round=started, client="bot"), model="m")
        bot_runs.told_queued()
        queued.append(bot_runs.queue_generation() != seen)
        return True

    monkeypatch.setattr(bot_runs, "wait_for_queue", queue_while_waiting)

    answer = waited_claim(launcher, 25)

    assert answer.status_code == 200 and answer.json()["round"] == started.pk and queued == [True]


def test_queueing_a_round_s_runs_tells_the_waiting_claims_once_committed(started, django_capture_on_commit_callbacks):
    seen = bot_runs.queue_generation()

    with django_capture_on_commit_callbacks(execute=True):
        bot_runs.queue(started)
        assert bot_runs.queue_generation() == seen

    assert bot_runs.queue_generation() == seen + 1 and bot_runs.wait_for_queue(seen, 0.0) is True


def test_a_claim_and_a_finish_each_tell_the_round_the_bot_s_run_status(started, launcher):
    run = claim(launcher).json()["run"]
    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "error_max_turns", "cost_usd": 0.1, "turns": 3,
                                                   "refusals": 0, "closing": ""},
                  format="json", HTTP_AUTHORIZATION=f"Bearer {KEY}")

    told = [event.body for event in Event.objects.filter(round_id=started.pk, kind="player.bot_run").order_by("id")]

    assert told == [{"side": "attack", "status": "running"}, {"side": "attack", "status": "finished"}]
