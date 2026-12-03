import pytest
from rest_framework.test import APIClient

from tests.training.round.conftest import bot_round, pvp, url
from training.content import bot_catalog
from training.models import BotRun, Player, Round
from training.round import debrief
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
    assert shown["card"]["technique"] and shown["prompt"]["stance"].startswith("This round's attack card is ")
    assert shown["watch_s"] is None
    assert second.status_code == 204
    launcher.credentials(HTTP_AUTHORIZATION=f"Bearer {shown['token']}")
    assert launcher.get(url(started, "attack/state/")).status_code == 200


def test_the_claimed_attack_brief_names_the_card_s_technique_in_the_korean_the_debrief_shows(started, launcher):
    shown = claim(launcher).json()
    card = bot_catalog.card(Player.objects.get(round=started, side="attack").card)

    assert f"name this technique in Korean only as {card.korean_name}" in shown["prompt"]["stance"], (
        "review r29 C2: the bot's intent lines called the card's 무차별 대입 무작위 대입")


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


def test_a_run_that_finished_with_an_error_is_failed_in_the_debrief(started, launcher):
    run = claim(launcher).json()["run"]

    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "error"}, format="json",
                  HTTP_AUTHORIZATION=f"Bearer {KEY}")

    assert [(line["status"], line["exit"]) for line in debrief.bot_lines(started)] == [("failed", "error")]


def test_a_run_that_stopped_while_its_round_ran_on_says_how_much_of_the_round_was_left(started, launcher):
    run = claim(launcher).json()["run"]

    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "success"}, format="json",
                  HTTP_AUTHORIZATION=f"Bearer {KEY}")

    [line] = debrief.bot_lines(started)
    left = (started.ends_at - BotRun.objects.get(pk=run).finished).total_seconds()
    [player] = PlayerLine(started.players.filter(client="bot"), many=True).data
    assert line["status"] == "finished" and line["left_of_round_s"] == int(left) > 60
    assert player["left_of_round_s"] == line["left_of_round_s"]


def test_a_bot_that_forfeits_its_round_ends_with_the_round_s_own_end_reason(started, launcher):
    claim(launcher)
    bot = started.players.get(client="bot")

    service.forfeit(started, bot)

    assert [line["exit"] for line in debrief.bot_lines(started)] == ["forfeit_attack"]


def test_a_bot_whose_round_ended_is_writing_its_closing_until_the_launcher_reports_it(started, launcher):
    run = claim(launcher).json()["run"]
    service.end_round(started, "forfeit_attack")

    [waiting] = debrief.bot_lines(started)
    launcher.post(f"/api/bot-runs/{run}/finish/", {"exit": "forfeit_attack", "turns": 64, "cost_usd": 1.07,
                                                   "closing": "3f9a2c1e: 포기함",
                                                   "intents": [{"row": "3f9a2c1e", "text": "포기함"}]},
                  format="json", HTTP_AUTHORIZATION=f"Bearer {KEY}")
    [written] = debrief.bot_lines(started)

    assert (waiting["writing"], waiting["intents"]) == (True, [])
    assert (written["writing"], written["intents"]) == (False, [{"row": "3f9a2c1e", "text": "포기함"}])


def test_a_bot_that_never_reports_its_closing_stops_being_shown_as_writing(started, launcher):
    claim(launcher)
    service.end_round(started, "forfeit_attack")
    BotRun.objects.update(finished=started.ended - debrief.bot_runs.CLOSING_WAIT)

    [line] = debrief.bot_lines(started)
    kept = debrief.cleaned({"bots": [{**line, "writing": True}], "timeline": []})

    assert line["writing"] is False
    assert kept["bots"][0]["writing"] is False
