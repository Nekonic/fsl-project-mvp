import time

import plays
from opening import refused_for_room

WARGAME = "w2"
BENIGN = "corp-normal-home"
ATTACK = "corp-option-flip"


def entry(kind: str, name: str) -> dict:
    listed = plays.example(WARGAME)["benign_requests" if kind == "benign" else "attack_requests"]
    return next(one for one in listed if one["name"] == name)


def opened_range() -> dict:
    deadline = time.monotonic() + plays.ROOM_WAIT
    while True:
        answer = plays.ask("staff_wargame_range", plays.operator(), wargame_id=WARGAME)
        if answer.status == 201:
            break
        if answer.status == 409:
            left = plays.ask("staff_wargame_range_close", plays.operator(), wargame_id=WARGAME)
            assert left.status == 204 and time.monotonic() < deadline, left.text
            continue
        assert refused_for_room(answer.status, answer.codes) and time.monotonic() < deadline, (
            f"could not open the writing range of {WARGAME}: {answer.status} {answer.text}")
        time.sleep(min(plays.retry_after(answer), 30.0))
    shown, deadline = answer.body, time.monotonic() + plays.BUILD_WAIT
    while shown["state"] == "building":
        assert time.monotonic() < deadline, f"the writing range was not ready within {plays.BUILD_WAIT}s"
        time.sleep(plays.POLL)
        shown = plays.done("staff_wargame_range_read", plays.operator(), wargame_id=WARGAME)
    assert shown["state"] == "ready", shown
    return shown


def tried(kind: str, name: str) -> dict:
    return plays.done("staff_wargame_try", plays.operator(), {"kind": kind, "entry": entry(kind, name)},
                      wargame_id=WARGAME)


def test_a_writing_range_answers_a_benign_try_and_an_attack_try_with_its_alert_and_the_objective_it_took():
    shown = opened_range()
    try:
        again = plays.ask("staff_wargame_range", plays.operator(), wargame_id=WARGAME)
        assert again.status == 409 and again.body["allocation"] == shown["allocation"], again.text

        served = tried("benign", BENIGN)
        assert served["status"] == 200 and served["answered"] is True, served
        assert served["lost"] == [] and served["body"], served

        attacked = tried("attack", ATTACK)
        expect = entry("attack", ATTACK)["expect"]
        assert any(alert["engine"] == "ids" and expect in alert["signature"] for alert in attacked["alerts"]), (
            attacked["alerts"], attacked["alerts_waited_seconds"])
        assert attacked["judge_error"] == "", attacked["judge_error"]
        assert [one["key"] for one in attacked["lost"]] == entry("attack", ATTACK)["objectives"], attacked
    finally:
        closed = plays.ask("staff_wargame_range_close", plays.operator(), wargame_id=WARGAME)
    assert closed.status == 204, closed.text
    assert plays.done("staff_wargame_range_read", plays.operator(), wargame_id=WARGAME)["state"] == "closed"
