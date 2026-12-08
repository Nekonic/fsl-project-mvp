from testing import factories
from tests.shape import refused
from tests.training.round.conftest import bot_round, published, url
from training.content import problems as content
from training.models import BotNote, BotRun, Player, Round, RoundRecord
from training.round import lifecycle as service
from training.round import records


class LastOne:
    def choice(self, seq):
        return seq[-1]


def test_round_create_refuses_a_card_field(as_learner, allocation, bot_problem, learner):
    answer = bot_round(as_learner, allocation, bot_problem, learner, {"step": "1", "card": "A1"})

    refused(answer, 400, "unknown_field", path="players.attack.bot.card")


def test_round_create_draws_the_card_from_the_problems_cards(as_learner, allocation, bot_problem, learner,
                                                             monkeypatch):
    monkeypatch.setattr(service, "CARD_DRAW", LastOne())

    answer = bot_round(as_learner, allocation, bot_problem, learner, {"step": "2"})

    assert answer.status_code == 201, answer.content
    seat = Player.objects.get(round_id=answer.json()["round"], side="attack")
    assert (seat.step, seat.card, seat.token_hash) == ("2", "A3", None)
    assert answer.json()["bot_tokens"] == {}


def test_a_defence_bot_seat_has_no_card(as_learner, allocation, learner):
    attack_problem = published(content.save_document(factories.round_problem(
        {"side": "attack"}, matchups=["atk_vs_bot"], objectives=["board-auth-user-admin"], bot_steps=["3"],
        cards=["A1"])))

    answer = bot_round(as_learner, allocation, attack_problem, learner, {"step": "3"}, matchup="atk_vs_bot")

    assert answer.status_code == 201, answer.content
    seat = Player.objects.get(round_id=answer.json()["round"], side="defence")
    assert (seat.step, seat.card) == ("3", "")


def test_round_read_and_debrief_hide_the_card_until_the_end(as_learner, allocation, bot_problem, learner,
                                                            monkeypatch):
    monkeypatch.setattr(service, "CARD_DRAW", LastOne())
    found = Round.objects.get(pk=bot_round(as_learner, allocation, bot_problem, learner,
                                           {"step": "1"}).json()["round"])
    service.start_round(found)

    running = as_learner.get(url(found))

    assert running.status_code == 200 and "A3" not in running.content.decode() and "T1190" not in running.content.decode()
    refused(as_learner.get(url(found, "debrief/")), 409, "round_running")
    service.end_round(found, "ended_by_operator")
    shown = as_learner.get(url(found, "debrief/")).json()
    assert shown["card"]["id"] == "A3" and shown["card"]["technique"] == "T1190"
    assert shown["card"]["notice"] == "mitre.copyright"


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
