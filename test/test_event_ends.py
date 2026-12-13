import time
from datetime import datetime

import pytest

import plays

LIMIT_S = 120
SETUP = plays.Setup(wargame="w1", title="Acceptance event ends board", time_limit_s=LIMIT_S)
ENDED_WITHIN_S = 2.0
JUDGED_WITHIN_S = 5.0
RECORDED_WITHIN_S = 2.0
READ_AFTER_S = 5.0
UNUSED_ADDRESS = "192.0.2.1"
KINDS = {"rule.applied", "round.ending", "round.ended", "round.judged"}


def at(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def first(events: list[dict], kind: str) -> dict | None:
    return next((event for event in events if event["kind"] == kind), None)


def quiet_until(when: float) -> None:
    time.sleep(max(0.0, when - time.time()))


def judged_quietly(played: plays.Played) -> tuple[dict, list[dict]]:
    quiet_until(at(plays.round_shown(played).body["judge_at"]) + plays.POLL + JUDGED_WITHIN_S)
    return plays.round_shown(played).body, plays.events(played, KINDS)


@pytest.fixture(scope="module")
def timed_round():
    with plays.Round("w1", SETUP) as played:
        reloaded = plays.tune_waf(played, plays.appended(played, plays.SITE_CONF, f"deny {UNUSED_ADDRESS};\n"))
        ends_at = at(plays.round_shown(played).body["ends_at"])
        quiet_until(ends_at + READ_AFTER_S)
        shown, events = judged_quietly(played)
        plays.replay(played)
        forfeited = plays.ask("defence_forfeit", played.defence, round_id=played.round)
        forfeit_shown, forfeit_events = judged_quietly(played)
        yield {"reloaded": reloaded, "ends_at": ends_at, "shown": shown, "events": events, "forfeited": forfeited,
               "forfeit_shown": forfeit_shown, "forfeit_events": forfeit_events}


def test_a_terminal_reload_is_recorded_within_two_seconds_of_going_live(timed_round):
    reloaded = timed_round["reloaded"]
    applied = [event for event in timed_round["events"] if event["kind"] == "rule.applied"
               and event["body"].get("version") == (reloaded.version or {}).get("version")
               and event["body"].get("engine") == "waf"]

    assert reloaded.ok, reloaded.text
    assert applied and applied[0]["body"].get("live_at"), timed_round["events"]
    lag = at(applied[0]["at"]) - at(applied[0]["body"]["live_at"])
    assert lag <= RECORDED_WITHIN_S, (
        f"user-orders #210: the WAF's reload notice records the version; it was recorded {lag:.1f}s after it went live")


def test_a_round_with_no_request_ends_at_its_limit_and_is_judged_on_its_timer(timed_round):
    shown, events = timed_round["shown"], timed_round["events"]
    ending, judged = first(events, "round.ending"), first(events, "round.judged")

    assert (shown["phase"], shown["end_reason"]) == ("ended", "time_limit"), shown
    assert ending is not None and abs(at(ending["at"]) - timed_round["ends_at"]) <= ENDED_WITHIN_S, (
        f"the round end timer should fire at ends_at {timed_round['ends_at']}: {ending}")
    assert judged is not None and abs(at(judged["at"]) - at(shown["judge_at"])) <= JUDGED_WITHIN_S, (
        f"the judge timer should fire at {shown['judge_at']} with no request: {judged}")


def test_a_forfeit_is_read_and_judged_with_no_request(timed_round):
    shown, events = timed_round["forfeit_shown"], timed_round["forfeit_events"]
    judged = first(events, "round.judged")

    assert timed_round["forfeited"].ok, timed_round["forfeited"].text
    assert (shown["phase"], shown["end_reason"]) == ("ended", "forfeit_defence"), shown
    assert judged is not None and abs(at(judged["at"]) - at(shown["judge_at"])) <= JUDGED_WITHIN_S, (
        f"the judge timer should fire at {shown['judge_at']} after the forfeit with no request: {judged}")
