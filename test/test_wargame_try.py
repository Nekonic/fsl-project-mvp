import time

import pytest

import plays

WARGAME = "w2"


@pytest.fixture(scope="module")
def writing_range():
    deadline = time.monotonic() + plays.ROOM_WAIT
    while (answer := plays.ask("staff_wargame_range", plays.operator(), wargame_id=WARGAME)).status != 201:
        if answer.status == 409:
            plays.done("staff_wargame_range_close", plays.operator(), wargame_id=WARGAME)
        else:
            plays.waited_for_room(answer, deadline)
    try:
        yield plays.eventually(lambda: plays.done("staff_wargame_range_read", plays.operator(), wargame_id=WARGAME),
                               lambda shown: shown["state"] != "building", plays.BUILD_WAIT)
    finally:
        plays.done("staff_wargame_range_close", plays.operator(), wargame_id=WARGAME)


def tried(kind: str, name: str) -> tuple[dict, dict]:
    entry = next(one for one in plays.example(WARGAME)[f"{kind}_requests"] if one["name"] == name)
    return entry, plays.done("staff_wargame_try", plays.operator(), {"kind": kind, "entry": entry}, wargame_id=WARGAME)


def test_an_author_s_benign_try_is_answered_and_an_attack_try_shows_its_alert_and_the_objective_it_took(writing_range):
    assert writing_range["state"] == "ready", writing_range

    _, served = tried("benign", "club-normal-home")
    assert (served["status"], served["answered"], served["lost"]) == (200, True, []) and served["body"], served

    entry, attacked = tried("attack", "club-photo-delete")
    assert any(entry["expect"] in alert["signature"] for alert in attacked["alerts"] if alert["engine"] == "ids"), (
        attacked["alerts"], attacked["alerts_waited_seconds"])
    assert [one["key"] for one in attacked["lost"]] == entry["objectives"], (attacked["lost"], attacked["judge_error"])
