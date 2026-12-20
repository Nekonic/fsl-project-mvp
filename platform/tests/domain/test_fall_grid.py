from datetime import datetime, timedelta, timezone
from itertools import product

from domain.scoring.fall import BY_ACTION, BY_ANSWER, BY_SUBMISSION, Answer, Fall, fall_of
from domain.scoring.objectives import Attempt

ZERO = datetime(2026, 12, 20, tzinfo=timezone.utc)
TRUTH = ("admin", "jiwoo")
SUBMITTED_AT = 2


def at(seconds):
    return ZERO + timedelta(seconds=seconds)


def any_of(least):
    return lambda held: len(held & set(TRUTH)) >= least


def the_account(account):
    return lambda held: account in held


def share_of(part):
    return lambda held: len(held & set(TRUTH)) >= part * len(TRUTH)


JUDGES = {"one value": any_of(1), "two values": any_of(2), "jiwoo's row": the_account("jiwoo"),
          "every value": share_of(1.0), "half the values": share_of(0.5)}
SUBMISSIONS = (frozenset(TRUTH), frozenset({"admin"}))
CREDITED = (None, Attempt(case_id="sqlmap-dump", marker="credited", started_at=at(0), ended_at=at(2), malicious=True,
                          detected=False, detection_ids=()),
            Attempt(case_id="sqlmap-dump", marker="credited", started_at=at(0), ended_at=at(3), malicious=True,
                    detected=False, detection_ids=()))


def answers_of(position):
    return [Answer(f"answer-{position}", at(ended), frozenset(holds), going)
            for ended, holds, going in product((0, 2, 3), ((), ("admin",), ("jiwoo",), TRUTH), (False, True))]


ANSWER_LISTS = ([[]] + [[one] for one in answers_of(0)]
                + [[one, two] for one, two in product(answers_of(0), answers_of(1))])


def cases():
    for answers, submitted, credited, (judge, takes) in product(ANSWER_LISTS, SUBMISSIONS, CREDITED, JUDGES.items()):
        yield answers, submitted, credited, judge, takes, fall_of(takes, submitted, answers, at(SUBMITTED_AT), credited)


CASES = tuple(cases())


def kept_in_order(answers):
    return sorted((one for one in answers if one.ended_at <= at(SUBMITTED_AT)), key=lambda one: one.ended_at)


def first_taking(answers, submitted, takes):
    held = frozenset()
    for one in kept_in_order(answers):
        held |= one.holds & submitted
        if takes(held):
            return one
    return None


def test_every_judge_here_takes_nothing_from_nothing():
    assert [judge for judge, takes in JUDGES.items() if takes(frozenset())] == []


def test_a_looted_objective_never_falls_after_its_submission():
    assert [case for case in CASES if case[-1].at > at(SUBMITTED_AT)] == []


def test_it_falls_with_the_first_kept_answer_whose_submitted_values_so_far_take_it():
    for answers, submitted, credited, judge, takes, fall in CASES:
        taking = first_taking(answers, submitted, takes)
        if taking is not None:
            assert fall == Fall(taking.ended_at, BY_SUBMISSION if taking.going else BY_ANSWER, taking.marker), (
                answers, submitted, judge)


def test_with_no_answer_taking_it_falls_at_the_credited_action_or_else_at_the_submission():
    for answers, submitted, credited, judge, takes, fall in CASES:
        if first_taking(answers, submitted, takes) is None:
            assert fall == (Fall(min(credited.ended_at, at(SUBMITTED_AT)), BY_ACTION, credited.marker) if credited
                            else Fall(at(SUBMITTED_AT), BY_SUBMISSION)), (answers, submitted, judge)


def test_an_answer_that_ends_after_the_fall_never_moves_it():
    later = Answer("later", at(SUBMITTED_AT), frozenset(TRUTH))
    for answers, submitted, credited, judge, takes, fall in CASES:
        if fall.marker and fall.marker.startswith("answer-"):
            assert fall_of(takes, submitted, [*answers, later], at(SUBMITTED_AT), credited) == fall, (
                answers, submitted, judge)


def test_values_held_but_not_submitted_never_time_the_fall():
    for answers, submitted, credited, judge, takes, fall in CASES:
        trimmed = [Answer(one.marker, one.ended_at, one.holds & submitted, one.going) for one in answers]

        assert fall_of(takes, submitted, trimmed, at(SUBMITTED_AT), credited) == fall, (answers, submitted, judge)


def test_submitting_only_the_values_the_answers_held_times_the_same_fall():
    for answers, submitted, credited, judge, takes, fall in CASES:
        if all(one.holds <= submitted for one in answers):
            held = frozenset().union(*(one.holds for one in answers))

            assert fall_of(takes, held, answers, at(SUBMITTED_AT), credited) == fall, (answers, submitted, judge)
