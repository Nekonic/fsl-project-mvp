from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.fall import (
    BY_ACTION,
    BY_ANSWER,
    BY_SUBMISSION,
    Answer,
    Fall,
    answered_until,
    capped,
    fall_of,
    values_held,
)
from domain.scoring.objectives import Attempt
from domain.types import ActionRecord, SentRequest

T0 = datetime(2026, 12, 11, 0, 30, 0, tzinfo=timezone.utc)
SUBMITTED = 10


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def answer(marker, ended, *holds, going=False):
    return Answer(marker, at(ended), frozenset(holds), going)


def credited(ended):
    return Attempt(case_id="run", marker="credited", started_at=at(0), ended_at=at(ended), malicious=None, detected=False,
                   detection_ids=())


ONE, BOTH = 1, 2


@pytest.mark.parametrize("needed, submitted, answers, credit, fall", [
    pytest.param(ONE, "ab", [answer("probe", 1), answer("later", 6, "a"), answer("took", 5, "a", "b")], credited(9),
                 Fall(at(5), BY_ANSWER, "took"), id="the first answer that held a submitted value"),
    pytest.param(BOTH, "ab", [answer("first", 3, "a"), answer("second", 5, "b"), answer("third", 7, "a", "b")], None,
                 Fall(at(5), BY_ANSWER, "second"), id="the answer that brought the last value it needs"),
    pytest.param(ONE, "a", [answer("other", 3, "b"), answer("took", 5, "a")], None,
                 Fall(at(5), BY_ANSWER, "took"), id="a value held but not submitted times nothing"),
    pytest.param(ONE, "a", [answer("took", SUBMITTED, "a")], credited(4),
                 Fall(at(SUBMITTED), BY_ANSWER, "took"), id="an answer that ended as it was submitted"),
    pytest.param(ONE, "a", [answer("late", 11, "a")], credited(4),
                 Fall(at(4), BY_ACTION, "credited"), id="no answer held it in time: the end of the credited action"),
    pytest.param(ONE, "a", [answer("going", SUBMITTED, "a", going=True)], credited(4),
                 Fall(at(SUBMITTED), BY_SUBMISSION, "going"), id="an answer still going at the submission"),
    pytest.param(ONE, "a", [], credited(12),
                 Fall(at(SUBMITTED), BY_ACTION, "credited"), id="a credited action that outlasts the submission"),
    pytest.param(BOTH, "ab", [answer("part", 3, "a")], None,
                 Fall(at(SUBMITTED), BY_SUBMISSION), id="neither: the submission itself"),
])
def test_a_looted_objective_falls_when_its_values_left(needed, submitted, answers, credit, fall):
    assert fall_of(lambda held: len(held) >= needed, frozenset(submitted), answers, at(SUBMITTED), credit) == fall


def test_a_value_is_held_by_an_answer_that_shows_it_in_any_encoding():
    truth = {"plain": "pbkdf2$plain=", "quoted": "pbkdf2$quoted/=", "plus": "a b/c", "escaped": 'q"/x', "gone": "never", "none": None,
             "empty": ""}
    page = 'pbkdf2$plain= next=pbkdf2%24quoted%2F%3D a+b%2Fc {"v": "q\\"\\/x"}'

    assert values_held(page, truth) == {"plain", "quoted", "plus", "escaped"}
    assert values_held("", truth) == frozenset()


def request(status, ended=4):
    return ActionRecord("r", "origin_request", "r", "window", "5.188.10.10", at(2), at(ended), status=status)


def run(*logged, ended=8):
    return ActionRecord("7", "tool", "run", "marker", "5.188.10.10", at(2), at(ended), sent=tuple(
        SentRequest(f"r{n}", "5.188.10.10", at(second), at(second), marker="run", status=status)
        for n, (second, status) in enumerate(logged)))


@pytest.mark.parametrize("action, running, until", [
    (request(200), False, 4), (request(None), False, 4), (request(200, ended=12), False, SUBMITTED),
    (request(403), False, None), (request(429), False, None), (request(503), False, None),
    (request(200, ended=2), True, SUBMITTED), (run(), True, SUBMITTED),
    (run((3, 200), (5, 200), (6, 403), (12, 200)), False, 5), (run((3, 200), (5, 200), (6, 403)), True, 5),
    (run((SUBMITTED, 200)), False, SUBMITTED), (run((3, 403), (6, 429)), False, None),
])
def test_an_action_is_answered_until_the_last_request_the_defence_let_through_before_the_submission(action, running, until):
    assert answered_until(action, at(SUBMITTED), running) == (None if until is None else at(until))


def test_an_answer_ends_no_later_than_the_last_request_of_its_run_that_was_let_through():
    exited, going = answer("run", 8, "a"), answer("run", SUBMITTED, "a", going=True)
    cut_off = run((3, 200), (5, 200), (6, 403))

    assert [capped(one, cut_off, at(SUBMITTED)) for one in (exited, going)] == [answer("run", 5, "a")] * 2
    assert [capped(one, none_sent, at(SUBMITTED)) for one in (exited, going) for none_sent in (None, run(ended=2), run((3, 403)))] == [
        exited, exited, exited, going, going, going]
    assert capped(answer("run", 4, "a"), cut_off, at(SUBMITTED)) == answer("run", 4, "a")
