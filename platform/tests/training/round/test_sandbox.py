from datetime import timedelta

from tests.shape import refused
from tests.training.round.conftest import url
from training.models import Round, RoundRecord
from training.round import lifecycle as service
from training.round import records


def sandbox_by(client, allocation, players=None):
    return client.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": "sandbox", "players": players or {"attack": {"open": True}, "defence": {"open": True}}}, format="json")


def seated(answer) -> dict[str, str | None]:
    return {player["side"]: player["username"] for player in answer.json()["players"]}


def test_a_learner_who_opens_a_sandbox_round_holds_both_seats_and_starts_it_alone(as_learner, allocation, learner):
    made = sandbox_by(as_learner, allocation)

    assert made.status_code == 201, made.content
    assert seated(made) == {"attack": learner.username, "defence": learner.username}
    found = Round.objects.get(pk=made.json()["round"])
    assert (found.matchup, found.problem) == ("sandbox", None)
    assert as_learner.post(url(found, "start/")).json() == {"phase": "running"}
    found.refresh_from_db()
    assert found.ends_at - found.started == timedelta(seconds=900)


def test_the_sandbox_player_reads_both_consoles_and_the_defence_mistakes_count(as_learner, allocation, learner):
    found = Round.objects.get(pk=sandbox_by(as_learner, allocation).json()["round"])
    as_learner.post(url(found, "start/"))

    attack = as_learner.get(url(found, "attack/state/"))
    defence = as_learner.get(url(found, "defence/state/"))

    assert (attack.status_code, defence.status_code) == (200, 200), (attack.content, defence.content)
    assert attack.json()["matchup"] == defence.json()["matchup"] == "sandbox"
    assert defence.json()["mistakes"] == {"counted": True, "allowed": 3, "left": 3, "made": []}


def test_a_learner_cannot_put_someone_else_in_a_sandbox_round(as_learner, allocation, other):
    refused(sandbox_by(as_learner, allocation, {"attack": {"username": other.username}, "defence": {"open": True}}),
            400, "creator_unseated", path="players")
    assert not Round.objects.exists()


def test_staff_name_one_account_for_both_seats_and_never_two(as_staff, allocation, learner, other):
    refused(sandbox_by(as_staff, allocation, {"attack": {"username": learner.username},
                                              "defence": {"username": other.username}}),
            400, "invalid_choice", path="players.defence.username")

    made = sandbox_by(as_staff, allocation, {"attack": {"username": learner.username}, "defence": {"open": True}})

    assert seated(made) == {"attack": learner.username, "defence": learner.username}


def test_a_sandbox_round_takes_no_problem(as_learner, allocation, problem):
    answer = as_learner.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": "sandbox", "problem": problem.pk, "players": {"attack": {"open": True}, "defence": {"open": True}}},
        format="json")

    refused(answer, 400, "problem_not_allowed", path="problem")


def test_a_sandbox_round_is_kept_as_one_record_with_the_learner_on_both_sides(as_learner, allocation, learner,
                                                                              settings):
    settings.JUDGE_AFTER_SECONDS = 0
    found = Round.objects.get(pk=sandbox_by(as_learner, allocation).json()["round"])
    service.start_round(found)
    service.end_round(Round.objects.get(pk=found.pk), "ended_by_operator")
    found.refresh_from_db()
    service.judge_late(found)
    records.keep_when_due(Round.objects.get(pk=found.pk))

    kept = RoundRecord.objects.get(round_number=found.pk)
    listed = as_learner.get("/api/records/").json()

    assert (kept.matchup, kept.attack_user, kept.defence_user) == ("sandbox", learner, learner)
    assert [line["matchup"] for line in listed] == ["sandbox"]


def test_a_sandbox_round_the_learner_ends_from_the_range_page_is_kept_as_ended_not_as_a_forfeit(
        as_learner, allocation, learner, settings):
    settings.JUDGE_AFTER_SECONDS = 0
    found = Round.objects.get(pk=sandbox_by(as_learner, allocation).json()["round"])
    service.start_round(found)
    service.end_round(Round.objects.get(pk=found.pk), "ended_by_operator", learner)
    found.refresh_from_db()
    service.judge_late(found)
    records.keep_when_due(Round.objects.get(pk=found.pk))

    kept = as_learner.get("/api/records/").json()[0]

    assert (kept["end_reason"], kept["ended_by"], kept["ended_by_role"]) == ("ended_by_operator", learner.username, "opener")


def test_another_learner_reaches_no_seat_and_no_console_of_a_sandbox_round(as_learner, allocation, other):
    found = Round.objects.get(pk=sandbox_by(as_learner, allocation).json()["round"])
    assert as_learner.post(url(found, "start/")).json() == {"phase": "running"}
    as_learner.force_authenticate(other)

    for side in ("attack", "defence"):
        refused(as_learner.post(url(found, f"players/{side}/join/")), 409, "player_taken")
    assert as_learner.get("/api/rounds/", {"state": "joinable"}).json() == []
    for side in ("attack", "defence"):
        assert as_learner.get(url(found, f"{side}/state/")).status_code == 403
    assert as_learner.get(url(found)).status_code == 403
