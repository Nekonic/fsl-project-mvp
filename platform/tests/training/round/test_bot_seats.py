from pathlib import Path

import pytest

from domain.round_rules import BOT, PLAYERS, Side
from testing import factories
from tests.shape import refused
from tests.training.round.conftest import bot_round, published, url
from training.content import problems as content
from training.models import BotNote, BotRun, Player, Round, RoundRecord
from training.round import lifecycle as service
from training.round import records

ROOT = Path(__file__).resolve().parents[4]


def test_round_create_seats_the_attack_bot_at_the_asked_step(as_learner, allocation, bot_problem, learner):
    answer = bot_round(as_learner, allocation, bot_problem, learner, {"step": "2"})

    assert answer.status_code == 201, answer.content
    seat = Player.objects.get(round_id=answer.json()["round"], side="attack")
    assert (seat.step, seat.token_hash) == ("2", None)
    assert answer.json()["bot_tokens"] == {}


def test_an_attack_problem_seats_the_defence_bot_at_the_asked_step(as_learner, allocation, learner):
    attack_problem = published(content.save_document(factories.round_problem(
        {"side": "attack"}, bot_steps=["3"])))

    answer = bot_round(as_learner, allocation, attack_problem, learner, {"step": "3"}, matchup="atk_vs_bot")

    assert answer.status_code == 201, answer.content
    assert Player.objects.get(round_id=answer.json()["round"], side="defence").step == "3"


def test_any_approved_learner_opens_a_bot_round(as_learner, allocation, bot_problem, learner):
    answer = bot_round(as_learner, allocation, bot_problem, learner, {"step": "1"})

    assert answer.status_code == 201, answer.json()


def test_a_learner_who_opens_a_bot_round_with_their_seat_open_takes_it(as_learner, allocation, bot_problem, learner):
    answer = as_learner.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "problem": bot_problem.pk, "matchup": "def_vs_bot",
        "players": {"attack": {"bot": {"step": "1"}}, "defence": {"open": True}}}, format="json")

    assert answer.status_code == 201, answer.content
    seat = Player.objects.get(round_id=answer.json()["round"], side="defence")
    assert seat.user == learner, "review r19: a solo learner had to press 참여 after making the round"


@pytest.mark.parametrize("matchup, bot_side, human_side", [("def_vs_bot", "attack", "defence"),
                                                           ("atk_vs_bot", "defence", "attack")])
def test_a_learner_cannot_seat_another_account_in_the_human_seat_of_a_bot_round(as_learner, allocation, other,
                                                                               matchup, bot_side, human_side):
    either = published(content.save_document(factories.round_problem({"side": "both"}, bot_steps=["1"])))

    answer = as_learner.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "problem": either.pk, "matchup": matchup,
        "players": {bot_side: {"bot": {"step": "1"}}, human_side: {"username": other.username}}}, format="json")

    refused(answer, 400, "creator_unseated", path="players")
    assert not Player.objects.filter(user=other).exists(), (
        "user-orders #199: the screen seats only the creator in a bot round; the API seated another member")


def test_staff_still_seat_any_account_in_the_human_seat_of_a_bot_round(as_staff, allocation, bot_problem, other):
    answer = bot_round(as_staff, allocation, bot_problem, other, {"step": "1"})

    assert answer.status_code == 201, answer.content
    assert Player.objects.get(round_id=answer.json()["round"], side="defence").user == other


def test_the_bot_s_own_output_rows_are_for_staff_only_and_a_learner_reads_the_debrief_without_them(
        as_learner, allocation, bot_problem, learner, staff, settings):
    settings.JUDGE_AFTER_SECONDS = 0
    found = service.start_round(Round.objects.get(pk=bot_round(as_learner, allocation, bot_problem, learner,
                                                               {"step": "1"}).json()["round"]))
    run = BotRun.objects.create(player=Player.objects.get(round=found, side="attack"), model="claude-haiku-5-5")
    BotNote.objects.create(run=run, at=found.started, kind="text",
                           text="라운드를 포기할지, 다른 경로를 시도할지는 운영자께서 정해 주셔야 합니다.")
    service.end_round(found, "ended_by_operator")
    found.refresh_from_db()
    service.judge_late(found)

    learner_sees = as_learner.get(url(found, "debrief/")).json()["timeline"]
    as_learner.force_authenticate(staff)
    staff_sees = as_learner.get(url(found, "debrief/")).json()["timeline"]
    records.keep(Round.objects.get(pk=found.pk))
    kept = RoundRecord.objects.get(round_number=found.pk)
    staff_record = as_learner.get(f"/api/records/{kept.pk}/").json()["debrief"]["timeline"]
    as_learner.force_authenticate(learner)
    learner_record = as_learner.get(f"/api/records/{kept.pk}/").json()["debrief"]["timeline"]

    assert [row for row in learner_sees + learner_record if row["kind"] == "bot_note"] == [], (
        "review r27 A2: the learner's debrief showed about 45 봇 출력 rows")
    assert [row["kind"] for row in staff_sees + staff_record].count("bot_note") == 2


BOT_SEAT_SAID = {Side.ATTACK: "공격 Agent", Side.DEFENCE: "방어 Agent"}


def test_the_readme_has_a_step_picked_for_every_seat_a_bot_takes():
    seats = {side for players in PLAYERS.values() for side, kind in players.items() if kind == BOT}
    said = [line for line in (ROOT / "README.md").read_text(encoding="utf-8").splitlines() if "Agent 난이도" in line]

    assert set(BOT_SEAT_SAID) == seats and said
    assert [line for line in said if any(word in line for word in BOT_SEAT_SAID.values())
            and not all(word in line for word in BOT_SEAT_SAID.values())] == []

