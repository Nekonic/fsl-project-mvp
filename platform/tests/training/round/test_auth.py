from datetime import timedelta

import pytest
from rest_framework.test import APIClient

from tests.shape import refused
from tests.training.round.conftest import url
from training.models import Player
from training.round import lifecycle, player_tokens

SEND = {"method": "GET", "path": "/"}


def bearing(token: str) -> APIClient:
    return APIClient(HTTP_AUTHORIZATION=f"Bearer {token}", enforce_csrf_checks=True)


@pytest.fixture
def token(running):
    return player_tokens.issue_token(running.players.get(side="attack"))


def test_a_token_plays_its_own_side_of_its_own_round_only(running, beside, token):
    bot = bearing(token)

    assert bot.get(url(running)).json()["round"] == running.pk
    assert bot.get(url(running, "attack/state/")).status_code == 200
    assert bot.post(url(running, "attack/requests/"), SEND, format="json").status_code == 200
    refused(bot.get(url(running, "defence/state/")), 403, "not_a_player")
    for rest in ("", "attack/state/", "defence/state/"):
        refused(bot.get(url(beside, rest)), 403, "not_a_player")
    refused(bot.post(f"/api/allocations/{running.allocation_id}/rounds/", {}, format="json"), 403, "not_operator")


@pytest.mark.parametrize("given", ["not-a-token", "\xff\xfe", "{token} extra", "{hash}"])
def test_what_is_no_live_token_is_not_signed_in(running, token, given):
    held = Player.objects.get(round=running, side="attack")

    answer = bearing(given.format(token=token, hash=held.token_hash)).get(url(running, "attack/state/"))

    refused(answer, 401, "not_signed_in")
    assert answer["WWW-Authenticate"] == 'Bearer realm="player"' and token not in held.token_hash


def test_a_token_reads_for_fifteen_minutes_after_the_end_writes_nothing_and_stops_when_it_is_revoked(running, token,
                                                                                                  moved_to):
    lifecycle.end_round(running, "ended_by_operator")
    ended, bot = lifecycle.Round.objects.get(pk=running.pk).ended, bearing(token)

    moved_to(ended + timedelta(minutes=14))
    assert bot.get(url(running, "attack/state/")).status_code == 200
    refused(bot.post(url(running, "attack/requests/"), SEND, format="json"), 409, "round_closed")
    player_tokens.revoke_token(running.players.get(side="attack"))
    refused(bot.get(url(running, "attack/state/")), 401, "not_signed_in")
    renewed = bearing(player_tokens.issue_token(running.players.get(side="attack")))
    assert renewed.get(url(running, "attack/state/")).status_code == 200
    moved_to(ended + timedelta(minutes=16))
    refused(renewed.get(url(running, "attack/state/")), 401, "not_signed_in")


@pytest.mark.parametrize("phase", ["created", "starting"])
def test_a_player_reads_a_round_before_it_runs_and_writes_nothing_to_it(browser, running, other, phase):
    lifecycle.Round.objects.filter(pk=running.pk).update(phase=phase, started=None, ends_at=None)
    browser.force_authenticate(other)

    assert browser.get(url(running, "attack/state/")).status_code == 200
    for path, asked in (("attack/requests/", SEND), ("attack/loot/", {"value": []}), ("attack/origins/next/", {}),
                        ("attack/forfeit/", {})):
        refused(browser.post(url(running, path), asked, format="json"), 409, "round_not_started")


def test_a_round_is_read_by_its_players_its_range_s_opener_and_staff_and_played_by_its_players_alone(
        browser, running, beside, learner, other, staff, make_user):
    routes = {"round": url(running), "attack": url(running, "attack/state/"), "defence": url(running, "defence/state/"),
              "operate": f"/api/allocations/{running.allocation_id}/rounds/",
              "keep": f"/api/allocations/{running.allocation_id}/heartbeat/"}

    def reached(user) -> set[str]:
        browser.force_authenticate(user)
        answers = {name: browser.post(path, {}, format="json") if name in ("operate", "keep") else browser.get(path)
                   for name, path in routes.items()}
        return {name for name, answer in answers.items() if answer.status_code not in (401, 403)}

    assert reached(learner) == {"round", "defence", "operate", "keep"} and reached(other) == {"round", "attack", "keep"}
    assert reached(staff) == {"round", "operate", "keep"}
    assert reached(beside.allocation.opened_by) == reached(make_user("outsider")) == reached(None) == set()
    for user in (other, beside.allocation.opened_by):
        browser.force_authenticate(user)
        for operated in ("start/", "end/"):
            refused(browser.post(url(running, operated)), 403, "not_operator")
    browser.force_authenticate(learner)
    refused(browser.get("/api/rounds/999999/attack/state/"), 404, "unknown_round")
    refused(browser.post("/api/allocations/999999/rounds/", {}, format="json"), 404, "unknown_allocation")
