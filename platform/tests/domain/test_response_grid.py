import math
from datetime import datetime, timedelta, timezone
from itertools import product

from domain.scoring.objectives import Attempt, first_response, seconds_to_answer
from domain.types import RESPONSE_ORIGIN, RESPONSE_VERSION, SPENT_BY_DENY, ResponseRecord

ZERO = datetime(2026, 12, 20, tzinfo=timezone.utc)
FALLS = (3, 7)
KINDS = ((True, True), (False, True), (False, None), (True, None))


def at(seconds):
    return None if seconds is None else ZERO + timedelta(seconds=seconds)


def attempt(position, started, source, marker, detected, malicious, alert_after):
    return Attempt(case_id=f"case-{position}", marker=marker, started_at=at(started), ended_at=at(started + 1),
                   malicious=malicious, detected=detected, detection_ids=(), source_ip=source,
                   first_alert_at=None if alert_after is None else at(started + alert_after))


def alone():
    for started, source, marker, (detected, malicious), alert_after in product(
            (0.0, 2.7), ("10.0.0.1", "10.0.0.2", None), ("m0", None), KINDS, (None, 0.5, 4.0)):
        yield (attempt(0, started, source, marker, detected, malicious, alert_after),)


def pairs():
    def shapes(position, started):
        return [attempt(position, started, source, f"m{position}", detected, malicious, alert_after)
                for source, (detected, malicious), alert_after in product(
                    ("10.0.0.1", "10.0.0.2"), KINDS[:3], (None, 0.5))]
    yield from product(shapes(0, 0.0), shapes(1, 2.5))


INSIDES = (*alone(), *pairs())
REFUSALS = ((frozenset(), frozenset()), (frozenset({"m0"}), frozenset()), (frozenset({"m0"}), frozenset({"m0"})),
            (frozenset({"m0", "m1"}), frozenset({"m0"})), (frozenset({"m0", "m1"}), frozenset({"m0", "m1"})),
            (frozenset({"m1"}), frozenset({"m1"})))
RECORDS = (*(ResponseRecord(at=at(when), kind=RESPONSE_ORIGIN, source_ip=source, by=by)
             for when, source, by in product((1, 3, 6), ("10.0.0.1", "10.0.0.2"), (SPENT_BY_DENY, "limit_req", "player"))),
           *(ResponseRecord(at=at(when), kind=RESPONSE_VERSION, replayed=replayed, refused=refused, version=1)
             for when, (replayed, refused) in product((1, 3, 6), REFUSALS)))
FEW = tuple(record for record in RECORDS if record.by == SPENT_BY_DENY
            or (record.kind == RESPONSE_VERSION and (record.replayed, record.refused) != REFUSALS[1]
                and (record.replayed, record.refused) != REFUSALS[3]))


def origins_of(inside):
    return {one.source_ip for one in inside if one.source_ip}


def counted_from(inside):
    alerts = [one.first_alert_at for one in inside if one.first_alert_at]
    return min(alerts) if alerts else inside[0].started_at


def refused_the_attack(record, inside):
    alerted = {one.marker for one in inside if one.detected and one.marker in record.replayed}
    attacks = {one.marker for one in inside if one.malicious and one.marker in record.replayed}
    if alerted:
        return alerted <= record.refused
    if attacks:
        return attacks <= record.refused
    return any(one.marker in record.refused for one in inside if one.marker)


def counts(record, inside, fell):
    if record.at >= fell:
        return False
    if record.kind == RESPONSE_ORIGIN:
        return record.by == SPENT_BY_DENY and record.source_ip in origins_of(inside)
    return counted_from(inside) <= record.at and refused_the_attack(record, inside)


def singles():
    for inside, record, fell in product(INSIDES, RECORDS, FALLS):
        yield inside, record, at(fell), first_response(at(fell), inside, (record,))


SINGLES = tuple(singles())


def test_no_action_draws_no_response():
    assert [record for record in RECORDS if first_response(at(FALLS[-1]), (), (record,)) is not None] == []


def test_a_counted_response_comes_before_the_objective_fell():
    assert [case for case in SINGLES if case[-1] is not None and not case[-1].at < case[2]] == []


def test_a_spent_origin_counts_only_as_a_deny_of_one_of_the_objective_s_own_origins():
    assert [case for case in SINGLES if case[-1] is not None and case[-1].kind == RESPONSE_ORIGIN
            and not (case[-1].by == SPENT_BY_DENY and case[-1].source_ip in origins_of(case[0]))] == []


def test_limit_req_and_the_attacker_s_own_switch_spend_nothing():
    assert [case for case in SINGLES if case[-1] is not None and case[-1].kind == RESPONSE_ORIGIN
            and case[-1].by != SPENT_BY_DENY] == []


def test_a_waf_version_counts_only_from_the_first_alert_and_when_its_replay_refused_the_attack():
    assert [case for case in SINGLES if case[-1] is not None and case[-1].kind == RESPONSE_VERSION
            and not (counted_from(case[0]) <= case[-1].at and refused_the_attack(case[-1], case[0]))] == []


def test_a_record_that_meets_the_rule_counts():
    assert [(inside, record, fell) for inside, record, fell, answered in SINGLES
            if (answered is not None) != counts(record, inside, fell)] == []


def test_the_counted_response_is_the_earliest_record_that_meets_the_rule_and_more_records_never_undo_it():
    for inside, first, second, fell in product(INSIDES[::4], FEW, FEW, FALLS):
        answered = first_response(at(fell), inside, (first, second))
        meeting = [record for record in (first, second) if counts(record, inside, at(fell))]

        assert (answered is None) == (not meeting), (inside, first, second, fell)
        if meeting:
            assert answered in meeting and answered.at == min(record.at for record in meeting)
            alone_answered = first_response(at(fell), inside, (first,))
            assert alone_answered is None or answered.at <= alone_answered.at


def test_the_response_time_is_whole_seconds_from_the_first_action_rounded_up_and_never_under_one():
    for inside, record, fell, answered in SINGLES:
        took = seconds_to_answer(inside, answered)
        if answered is None:
            assert took is None
        else:
            assert took == max(1, math.ceil((answered.at - inside[0].started_at).total_seconds())), (inside, record)
            assert isinstance(took, int) and took >= 1
