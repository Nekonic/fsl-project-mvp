import math
from datetime import datetime, timedelta, timezone
from itertools import product

from domain.scoring.objectives import Attempt, first_response, seconds_to_answer
from domain.types import RESPONSE_ORIGIN, RESPONSE_REFUSED, SPENT_BY_DENY, ResponseRecord

ZERO = datetime(2026, 12, 20, tzinfo=timezone.utc)
FALLS = (3, 7)


def at(seconds):
    return None if seconds is None else ZERO + timedelta(seconds=seconds)


def attempt(position, started, source, refused_after):
    return Attempt(case_id=f"case-{position}", marker=f"m{position}", started_at=at(started),
                   ended_at=at(started + 1), malicious=None, detected=False, detection_ids=(), source_ip=source,
                   refused_at=None if refused_after is None else at(started + refused_after))


def shapes(position, started):
    return [attempt(position, started, source, refused_after)
            for source, refused_after in product(("10.0.0.1", "10.0.0.2", None), (None, 0.5, 4.0, 6.0))]


INSIDES = (*((one,) for one in shapes(0, 0.0)), *product(shapes(0, 0.0), shapes(1, 2.5)))
SPENDS = tuple(ResponseRecord(at=at(when), kind=RESPONSE_ORIGIN, source_ip=source, by=by)
               for when, source, by in product((1, 3, 6), ("10.0.0.1", "10.0.0.2"), (SPENT_BY_DENY, "limit_req")))


def origins_of(inside):
    return {one.source_ip for one in inside if one.source_ip}


def meeting(inside, spends, fell):
    denies = [spend.at for spend in spends if spend.by == SPENT_BY_DENY and spend.source_ip in origins_of(inside)]
    refusals = [one.refused_at for one in inside if one.refused_at is not None]
    return sorted(when for when in denies + refusals if when < fell)


def singles():
    for inside, spend, fell in product(INSIDES, SPENDS, FALLS):
        yield inside, spend, at(fell), first_response(at(fell), inside, (spend,))


SINGLES = tuple(singles())


def test_no_action_draws_no_response():
    assert [spend for spend in SPENDS if first_response(at(FALLS[-1]), (), (spend,)) is not None] == []


def test_a_counted_response_comes_before_the_objective_fell():
    assert [case for case in SINGLES if case[-1] is not None and not case[-1].at < case[2]] == []


def test_a_spent_origin_counts_only_as_a_deny_of_an_origin_the_actions_came_from():
    assert [case for case in SINGLES if case[-1] is not None and case[-1].kind == RESPONSE_ORIGIN
            and not (case[-1].by == SPENT_BY_DENY and case[-1].source_ip in origins_of(case[0]))] == []


def test_a_refusal_counts_only_for_an_action_the_waf_refused_before_the_fall():
    assert [case for case in SINGLES if case[-1] is not None and case[-1].kind == RESPONSE_REFUSED
            and case[-1].at not in {one.refused_at for one in case[0]}] == []


def test_the_response_is_the_earliest_deny_or_refusal_before_the_fall():
    assert [(inside, spend, fell) for inside, spend, fell, answered in SINGLES
            if (None if answered is None else answered.at) != next(iter(meeting(inside, (spend,), fell)), None)] == []


def test_the_response_time_is_whole_seconds_from_the_first_action_rounded_up_and_never_under_one():
    for inside, spend, fell, answered in SINGLES:
        took = seconds_to_answer(inside, answered)
        if answered is None:
            assert took is None
        else:
            assert took == max(1, math.ceil((answered.at - inside[0].started_at).total_seconds())), (inside, spend)
            assert isinstance(took, int) and took >= 1
