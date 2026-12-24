import json
from pathlib import Path

import pytest
import yaml

from telemetry import events as log
from telemetry import stream
from tests.shape import refused
from tests.training.round.conftest import cloud, pvp
from training.round import allocation as allocations
from training.round import lifecycle

__all__ = ["cloud"]

ROUND = "/api/rounds/{round_id}/"
STREAM = f"{ROUND}events/stream/"
SIDES = ("attack", "defence")
SHARED = {
    ROUND: {"allocation", "end_reason", "ended", "ended_by", "ended_by_role", "ending", "ends_at", "judge_at",
            "matchup", "opened_by", "operated", "phase", "players", "problem", "starting_since", "round", "started", "wargame",
            "wargame_shown"},
    f"{ROUND}events/": {"events", "next", "judged", "more"},
    f"{ROUND}score/": {"errors"},
    f"{ROUND}topology/": {"edges", "nodes", "zones"},
    f"{ROUND}site/requests/": set(),
    f"{ROUND}terminal-auth/attack/": {"errors"},
    f"{ROUND}terminal-auth/defence/": {"errors"},
    f"{ROUND}terminal-auth/ids/": {"errors"},
    STREAM: {"next", "judged", "settled"},
}
FILLED = {"run_id": "1", "test_id": "1", "sid": "9000001", "version": "1"}
DOCUMENTED = yaml.safe_load((Path(__file__).resolve().parents[3] / "openapi/schema.yaml").read_text())["paths"]
READS = sorted(path for path, item in DOCUMENTED.items() if path.startswith(ROUND) and "get" in item)
OF_A_SIDE = {path: side for path in READS for side in SIDES if path.startswith(f"{ROUND}{side}/")}


@pytest.fixture
def seated(cloud, make_user):
    seats = {}
    for number, wargame in ((1, "w1"), (2, "w2")):
        players = {side: make_user(f"{side}{number}") for side in SIDES}
        allocation = allocations.open_allocation(players["attack"], wargame)
        seats[number] = lifecycle.start_round(pvp(allocation, players["attack"], players["defence"])), players
        log.append(seats[number][0].pk, "objective.lost", {"key": "admin", "name": "admin",
                                                           "attributed_marker": "act-1"})
    return seats


def read(browser, player, path, round_id):
    browser.force_authenticate(player)
    return browser.get(path.format(round_id=round_id, **FILLED))


def test_every_read_of_a_round_is_one_side_s_or_named_here_with_what_either_player_may_see():
    assert OF_A_SIDE and [path for path in READS if path not in OF_A_SIDE.keys() | SHARED.keys()] == []


@pytest.mark.parametrize("path", OF_A_SIDE)
def test_a_side_s_read_refuses_the_player_across_the_table_and_the_same_side_of_another_round(browser, seated, path):
    side = OF_A_SIDE[path]
    across = next(one for one in SIDES if one != side)

    for number, other in ((1, 2), (2, 1)):
        for player in (seated[number][1][across], seated[other][1][side]):
            refused(read(browser, player, path, seated[number][0].pk), 403, "not_a_player")


@pytest.mark.parametrize("side", SIDES)
def test_a_shared_read_shows_a_player_only_its_named_keys_and_nobody_of_another_round(
        browser, seated, monkeypatch, side):
    monkeypatch.setattr(stream, "KEEP_ALIVE_SECONDS", 0.05)
    found, players = seated[1]
    for path in SHARED:
        answer = read(browser, players[side], path, found.pk)
        if path == STREAM:
            sent = []
            for chunk in answer.streaming_content:
                sent.append(chunk if isinstance(chunk, str) else chunk.decode())
                if sent[-1] == stream.KEEP_ALIVE:
                    break
            text = "".join(sent)
            body = json.loads(next(line for line in text.splitlines() if line.startswith("data: "))[6:])
        else:
            text, body = answer.content.decode(), answer.json() if answer.content else {}

        assert (set(body) if isinstance(body, dict) else set()) <= SHARED[path], path
        assert not [key for key in ("snapshot", "baseline", "attributed_marker") if f'"{key}"' in text], path
        refused(read(browser, seated[2][1][side], path, found.pk), 403, "not_a_player")


@pytest.mark.parametrize("query", ["", "tail=true", "kinds=action.sent"])
def test_the_attacker_s_cursor_never_shows_that_the_defence_did_something(browser, seated, query):
    found, players = seated[1]
    sent = log.append(found.pk, "action.sent", {"action": 1, "kind": "case", "status": 200})
    for hidden in (("alert.seen", {"alert": 1, "engine": "waf", "signature": "sqli"}),
                   ("rule.applied", {"engine": "waf", "version": 2, "source": "terminal"}),
                   ("defence.mistake", {"mistake": "blocked", "engine": "waf", "count": 1, "left": 2})):
        log.append(found.pk, *hidden, player_side="defence")

        assert read(browser, players["attack"], f"{ROUND}events/?{query}", found.pk).json()["next"] == sent.pk
