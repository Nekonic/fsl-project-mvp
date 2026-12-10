from datetime import datetime, timedelta, timezone

from domain.scoring.fall import (
    BY_ACTION,
    BY_ANSWER,
    BY_SUBMISSION,
    Answer,
    answered_until,
    capped,
    encodings,
    fall_of,
    values_held,
)
from domain.scoring.objectives import (
    ORIGIN_SPENT_AFTER_LOSS,
    VERSION_AFTER_LOSS,
    Attempt,
    breaches,
)
from domain.types import RESPONSE_ORIGIN, RESPONSE_VERSION, ActionRecord, ObjectiveRecord, ResponseRecord, SentRequest

UTC9 = timezone(timedelta(hours=9))
ORIGIN = "5.188.10.108"
TRUTH = {"admin": "pbkdf2_sha256$600000$salt$adminhash=", "jiwoo": "pbkdf2_sha256$600000$salt$jiwoohash=",
         "minsu": "pbkdf2_sha256$600000$salt$minsuhash="}


def clock(hour, minute, second):
    return datetime(2026, 12, 11, hour, minute, second, tzinfo=UTC9)


def any_one(held):
    return len(held) >= 1


def every_one(held):
    return held >= set(TRUTH)


def sqlmap_run(started, ended, marker="run-1"):
    return Attempt(case_id=marker, marker=marker, started_at=started, ended_at=ended, malicious=None, detected=False,
                   detection_ids=(), source_ip=ORIGIN)


def test_a_value_is_held_by_an_answer_that_shows_it_in_any_encoding_the_probes_hide():
    page = '{"rows": [["admin", "pbkdf2_sha256$600000$salt$adminhash="]]}'
    quoted = "next=pbkdf2_sha256%24600000%24salt%24jiwoohash%3D"

    assert values_held(page, TRUTH) == {"admin"}
    assert values_held(quoted, TRUTH) == {"jiwoo"}
    assert values_held("no account here", TRUTH) == frozenset()
    assert TRUTH["admin"] in encodings(TRUTH["admin"])


def test_the_fall_is_the_end_of_the_first_answer_that_held_the_submitted_values():
    answers = [Answer("probe", clock(0, 33, 12), frozenset()),
               Answer("run-1", clock(0, 35, 12), frozenset({"admin", "jiwoo"})),
               Answer("run-2", clock(0, 36, 30), frozenset({"admin", "jiwoo"}))]

    fall = fall_of(any_one, frozenset({"admin"}), answers, clock(0, 36, 47))

    assert (fall.at, fall.by, fall.marker) == (clock(0, 35, 12), BY_ANSWER, "run-1")


def test_values_spread_over_answers_fall_when_the_last_one_needed_left():
    answers = [Answer("first", clock(0, 31, 0), frozenset({"admin"})),
               Answer("second", clock(0, 33, 0), frozenset({"jiwoo", "minsu"}))]

    fall = fall_of(every_one, frozenset(TRUTH), answers, clock(0, 40, 0))

    assert (fall.at, fall.marker) == (clock(0, 33, 0), "second")


def test_a_value_the_attacker_did_not_submit_does_not_time_the_fall():
    answers = [Answer("other", clock(0, 31, 0), frozenset({"minsu"})),
               Answer("took", clock(0, 33, 0), frozenset({"admin"}))]

    assert fall_of(any_one, frozenset({"admin"}), answers, clock(0, 40, 0)).marker == "took"


def test_an_answer_that_ended_after_the_submission_did_not_bring_the_values():
    late = [Answer("late", clock(0, 41, 0), frozenset({"admin"}))]

    assert fall_of(any_one, frozenset({"admin"}), late, clock(0, 40, 0)).by == BY_SUBMISSION


def test_with_no_answer_holding_them_the_credited_action_s_end_times_the_fall():
    credited = sqlmap_run(clock(0, 33, 33), clock(0, 35, 12), "typed")

    fall = fall_of(any_one, frozenset({"admin"}), [], clock(0, 36, 47), credited)

    assert (fall.at, fall.by, fall.marker) == (clock(0, 35, 12), BY_ACTION, "typed")


def test_a_credited_action_still_running_at_the_submission_falls_at_the_submission():
    running = sqlmap_run(clock(0, 33, 33), clock(0, 37, 0))

    assert fall_of(any_one, frozenset({"admin"}), [], clock(0, 36, 47), running).at == clock(0, 36, 47)


def test_with_neither_the_submission_times_the_fall():
    fall = fall_of(any_one, frozenset({"admin"}), [], clock(0, 36, 47))

    assert (fall.at, fall.by, fall.marker) == (clock(0, 36, 47), BY_SUBMISSION, None)


def round_1628(responses):
    run = sqlmap_run(clock(0, 33, 33), clock(0, 35, 12))
    answers = [Answer(run.marker, run.ended_at, frozenset({"admin", "jiwoo"}))]
    fall = fall_of(any_one, frozenset({"admin", "jiwoo"}), answers, clock(0, 36, 47))
    refused = [sqlmap_run(clock(0, 35, 55), clock(0, 36, 40), "refused")]
    lost = ObjectiveRecord("board-auth-user-partial", "partial", achieved_at=fall.at, by_loot=True)
    return fall, breaches([lost], [run, *refused], responses)[0]


def test_round_1628_a_block_after_the_data_left_is_no_response():
    waf_on = ResponseRecord(at=clock(0, 35, 50), kind=RESPONSE_VERSION, version=2,
                            replayed=frozenset({"run-1"}), refused=frozenset({"run-1"}))
    denied = ResponseRecord(at=clock(0, 36, 10), kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")

    fall, breach = round_1628([waf_on, denied])

    assert fall.at == clock(0, 35, 12)
    assert (breach.responded, breach.response_seconds) == (False, None)
    assert [one.why for one in breach.missed] == [VERSION_AFTER_LOSS, ORIGIN_SPENT_AFTER_LOSS]


def test_round_1628_turned_around_a_deny_before_the_data_left_is_a_response():
    denied = ResponseRecord(at=clock(0, 35, 0), kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")

    fall, breach = round_1628([denied])

    assert breach.responded is True
    assert breach.response_seconds == 87
    assert breach.response.at == clock(0, 35, 0) < fall.at


def typed_request(at, status):
    return ActionRecord(action_id=f"log:{at.minute}{at.second}", kind="origin_request", marker=f"log:{at.minute}{at.second}",
                        correlation="window", source_ip=ORIGIN, started_at=at, ended_at=at, status=status)


def run_record(started, ended, logged=()):
    return ActionRecord(action_id="7", kind="tool", marker="run-1", correlation="marker", source_ip=ORIGIN,
                        started_at=started, ended_at=ended,
                        sent=tuple(SentRequest(key=f"r{n}", ip=ORIGIN, started=at, ended=at, marker="run-1",
                                               status=status) for n, (at, status) in enumerate(logged)))


CUT_OFF = [(clock(0, 34, 10), 200), (clock(0, 35, 49), 200), (clock(0, 35, 51), 403), (clock(0, 36, 29), 403)]


def test_a_request_the_defence_refused_brought_nothing_back():
    submitted = clock(0, 36, 47)

    assert [answered_until(typed_request(clock(0, 36, 40), status), submitted) for status in (403, 429, 503)] == [
        None, None, None]
    assert answered_until(typed_request(clock(0, 34, 10), 200), submitted) == clock(0, 34, 10)
    assert answered_until(typed_request(clock(0, 34, 10), None), submitted) == clock(0, 34, 10)


def test_a_run_is_answered_until_the_last_of_its_requests_the_waf_let_through_before_the_submission():
    run = run_record(clock(0, 33, 33), clock(0, 36, 30), CUT_OFF)

    assert answered_until(run, clock(0, 36, 47)) == clock(0, 35, 49)
    assert answered_until(run, clock(0, 34, 30)) == clock(0, 34, 10)
    assert answered_until(run_record(clock(0, 33, 33), clock(0, 36, 30), CUT_OFF[2:]), clock(0, 36, 47)) is None


def test_a_run_still_going_is_answered_until_the_submission_not_its_start():
    going = run_record(clock(0, 33, 33), clock(0, 33, 33))

    assert answered_until(going, clock(0, 36, 47), running=True) == clock(0, 36, 47)
    assert answered_until(run_record(clock(0, 33, 33), clock(0, 33, 33), CUT_OFF), clock(0, 36, 47),
                          running=True) == clock(0, 35, 49)


def test_an_answer_ends_with_the_last_request_of_its_action_the_waf_let_through():
    run = run_record(clock(0, 33, 33), clock(0, 36, 30), CUT_OFF)
    exited = Answer("run-1", clock(0, 36, 30), frozenset({"admin"}))
    going = Answer("run-1", clock(0, 36, 47), frozenset({"admin"}), going=True)

    assert capped(exited, run, clock(0, 36, 47)) == Answer("run-1", clock(0, 35, 49), frozenset({"admin"}))
    assert capped(going, run, clock(0, 36, 47)) == Answer("run-1", clock(0, 35, 49), frozenset({"admin"}))
    assert capped(exited, None, clock(0, 36, 47)) == exited
    assert capped(going, run_record(clock(0, 33, 33), clock(0, 33, 33)), clock(0, 36, 47)) == going


def test_an_answer_still_going_at_the_submission_times_the_fall_by_the_submission():
    going = [Answer("run-1", clock(0, 36, 47), frozenset({"admin"}), going=True)]

    fall = fall_of(any_one, frozenset({"admin"}), going, clock(0, 36, 47))

    assert (fall.at, fall.by, fall.marker) == (clock(0, 36, 47), BY_SUBMISSION, "run-1")
