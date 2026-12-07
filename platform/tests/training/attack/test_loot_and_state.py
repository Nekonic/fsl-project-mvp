import json

import pytest

from django.utils import timezone

from scoring import baseline as referee
from scoring import losses
from tests import rounds
from tests.scoring.targets import TRUTH, board_target
from tests.training.attack.conftest import codes, url
from training.attack import actions

pytestmark = pytest.mark.django_db


@pytest.fixture
def looted_round(attacker):
    referee.take_baseline(attacker.round, board_target())
    return attacker.round


def test_loot_is_judged_by_the_referee_and_never_echoes_the_secret(as_attacker, looted_round):
    answer = as_attacker.post(url(looted_round, "loot/"), {"value": [{"username": "admin", "hash": TRUTH["admin"]}]},
                              format="json")

    body = answer.json()
    assert answer.status_code == 200
    assert body["lost"] is True and body["objective"]["key"] == "board-auth-user-admin"
    assert TRUTH["admin"] not in json.dumps(body)


def test_loot_that_takes_several_tiers_names_every_objective_that_fell(as_attacker, looted_round):
    answer = as_attacker.post(url(looted_round, "loot/"), {"value": [{"username": "admin", "hash": TRUTH["admin"]}]},
                              format="json")

    assert [one["key"] for one in answer.json()["objectives"]] == ["board-auth-user-admin", "board-auth-user-partial"]


def test_the_table_sqlmap_prints_is_taken_as_pasted_text(as_attacker, looted_round):
    width = max(len(digest) for digest in TRUTH.values())
    border = "+----------+" + "-" * (width + 2) + "+"
    table = "\n".join([border, f"| username | {'password'.ljust(width)} |", border,
                       *(f"| {name.ljust(8)} | {digest.ljust(width)} |" for name, digest in TRUTH.items()), border])

    answer = as_attacker.post(url(looted_round, "loot/"), {"value": f"Table: auth_user\n{table}\n"}, format="json")

    assert answer.status_code == 200 and answer.json()["lost"] is True


def test_pasted_text_with_no_username_and_hash_columns_is_refused_as_unreadable(as_attacker, looted_round):
    answer = as_attacker.post(url(looted_round, "loot/"), {"value": "nothing here"}, format="json")

    assert answer.status_code == 400 and "loot_format" in codes(answer)


def test_wrong_loot_loses_nothing(as_attacker, looted_round):
    answer = as_attacker.post(url(looted_round, "loot/"), {"value": [{"username": "admin", "hash": "nope"}]},
                              format="json")

    assert answer.json()["lost"] is False and answer.json()["objective"] is None


def test_the_state_says_whether_the_wargame_takes_loot(as_attacker, looted_round):
    assert as_attacker.get(url(looted_round, "state/")).json()["takes_loot"] is True
    assert actions.state(rounds.opened(rounds.problem("corp"))).takes_loot is False


def test_the_state_names_the_brief_the_target_the_objectives_and_every_origin(as_attacker, looted_round):
    as_attacker.post(url(looted_round, "loot/"), {"value": [{"username": "admin", "hash": TRUTH["admin"]}]},
                     format="json")

    state = as_attacker.get(url(looted_round, "state/")).json()

    assert (state["round"], state["phase"], state["matchup"]) == (looted_round.pk, "running", "def_vs_bot")
    assert state["brief"]["title"] == "Placeholder round"
    assert state["target"] == {"public_url": "http://board.range.fsl.aps.or.kr", "hosts": ["board.range.fsl.aps.or.kr"]}
    shown = {objective["key"]: objective["state"] for objective in state["objectives"]}
    assert (shown["board-auth-user-admin"], shown["board-auth-user-full"]) == ("lost", "kept")
    assert all(set(objective) == {"key", "name", "state", "penalty"} for objective in state["objectives"])
    assert not any(objective["penalty"] for objective in state["objectives"])
    assert [origin["id"] for origin in state["origins"]] == ["ru", "br", "us"]
    assert all(origin["spent_at"] is None and origin["spent_by"] == "" for origin in state["origins"])


def test_before_the_start_the_state_answers_and_the_cases_say_the_round_has_not_started(browser, learner, cloud):
    waiting = rounds.opened(rounds.problem(), phase="created")
    waiting.snapshot, waiting.started = {}, None
    waiting.save(update_fields=["snapshot", "started"])
    browser.force_authenticate(rounds.playing(waiting, "attack", learner).user)

    state, cases = browser.get(url(waiting, "state/")), browser.get(url(waiting, "cases/"))

    assert (state.status_code, state.json()["phase"], state.json()["takes_loot"]) == (200, "created", False)
    assert (cases.status_code, codes(cases)) == (409, ["round_not_started"])


def test_the_state_marks_objectives_lost_to_the_defender_s_failure(as_attacker, looted_round):
    losses.penalise_kept(looted_round, timezone.now())

    state = as_attacker.get(url(looted_round, "state/")).json()

    assert state["objectives"] and all(objective["state"] == "lost" and objective["penalty"]
                                       for objective in state["objectives"])
