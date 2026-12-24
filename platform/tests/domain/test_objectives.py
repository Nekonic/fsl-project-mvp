from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.objectives import Attempt, attack_actions, attempts, attribute, breaches
from domain.types import ActionRecord, ObjectiveRecord, SentRequest

T0 = datetime(2026, 12, 11, 9, 0, 0, tzinfo=timezone.utc)
A, B, CUSTOMER = "5.188.10.10", "181.8.0.10", "10.20.0.31"
REFUSED, ANSWERED = 403, 200


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def sent(marker, start, source_ip=A, statuses=(), lasted=1.0):
    return ActionRecord(marker, "request", marker, "marker", source_ip, at(start), at(start + lasted),
                        status=statuses[-1] if statuses else None, sent=tuple(
                            SentRequest(f"{marker}{n}", source_ip, at(start), at(start), marker=marker, status=status)
                            for n, status in enumerate(statuses)))


def fired(marker, start, source_ip=A, malicious=True):
    return ActionRecord(marker, "case", marker, "marker", source_ip, at(start), at(start + 1), case_id=marker,
                        malicious=malicious)


def lost(actions, by_loot=False, fell=30.0, timed_marker=None, penalty=False):
    objectives = [ObjectiveRecord("kept", "kept"),
                  ObjectiveRecord("db", "Database", at(fell), by_loot=by_loot, penalty=penalty, timed_marker=timed_marker)]
    tried = attempts([action.as_case() for action in actions])
    [breach] = breaches(objectives, tried)
    assert (breach.key, breach.name) == ("db", "Database")
    return breach, [] if penalty else [one.marker for one in attack_actions(objectives[1], tried)]


@pytest.mark.parametrize("actions, fall, held, named", [
    pytest.param([sent("late", 5), sent("early", 1, B)], {}, ["early", "late"], "late",
                 id="every attack before the fall, the last one named"),
    pytest.param([sent("dump", 1), fired("customer", 2, CUSTOMER, malicious=False)], {}, ["dump"], "dump",
                 id="a customer's request is no attack"),
    pytest.param([sent("dump", 29, lasted=300)], {}, ["dump"], "dump", id="an attack still running"),
    pytest.param([sent("dump", 1), sent("change", 30.2)], {}, ["dump", "change"], "change",
                 id="a change stamped up to 200 ms before its own request, each clock 100 ms off"),
    pytest.param([sent("change", 29.8), sent("next", 30.11)], {}, ["change", "next"], "change",
                 id="an attack under way at the fall is named over one that began after it"),
    pytest.param([sent("change", 29.6, lasted=0.3), sent("next", 30.17)], {}, ["change", "next"], "change",
                 id="an attack whose answer came just before the fall is still under way, each clock 100 ms off"),
    pytest.param([sent("dump", 1), sent("after", 30.201)], {}, ["dump"], "dump", id="past both clocks"),
    pytest.param([sent("dump", 1), sent("after", 30.001)], {"by_loot": True}, ["dump"], "dump",
                 id="loot falls on one clock and takes no slack"),
    pytest.param([sent("dump", 1), sent("took", 30.004), sent("after", 30.005)], {"by_loot": True, "timed_marker": "took"},
                 ["dump", "took"], "took",
                 id="but for the action whose answer timed the fall"),
    pytest.param([sent("took", 1), sent("browse", 5)], {"by_loot": True, "timed_marker": "took"}, ["took", "browse"], "took",
                 id="the action that timed the fall is named over a later one"),
    pytest.param([sent("dump", 1), sent("browse", 5)], {"timed_marker": "gone"}, ["dump", "browse"], "browse",
                 id="a timing action the round no longer holds"),
    pytest.param([sent("dump", 1, statuses=[ANSWERED, REFUSED]), sent("tried", 5, statuses=[REFUSED, 429])], {"by_loot": True},
                 ["dump", "tried"], "dump", id="a run refused in every request brought no loot, one answered once did"),
    pytest.param([sent("dump", 1), sent("tried", 5, statuses=[REFUSED])], {}, ["dump", "tried"], "tried",
                 id="a change may come from a request that read refused"),
    pytest.param([sent("after", 40)], {}, [], None, id="none"),
    pytest.param([sent("dump", 1)], {"penalty": True}, [], None, id="a penalty is the platform's rule and no attack's"),
])
def test_a_loss_holds_the_attacks_before_the_fall_and_names_one(actions, fall, held, named):
    starts = {action.marker: action.started_at for action in actions}

    breach, before = lost(actions, **fall)

    assert before == held and breach.penalty == fall.get("penalty", False)
    assert breach.attributed_marker == named
    assert breach.first_action_at == (starts[held[0]] if held else None)


def attempt(case_id, start, malicious=None):
    return Attempt(case_id=case_id, marker=case_id, started_at=at(start), ended_at=at(start + 1), malicious=malicious)


@pytest.mark.parametrize("tried, credited", [
    ([attempt("dump", 1, True), attempt("dump", 4, True), attempt("search", 6, True), attempt("request", 8)], ("dump", 4)),
    ([attempt("search", 1, True), attempt("request", 8), attempt("late", 11, True)], ("request", 8)),
    ([attempt("dump", 1), attempt("search", 6)], ("search", 6)),
    ([attempt("normal", 1, False), attempt("late", 10.01)], None),
])
def test_loot_is_credited_to_the_last_case_aimed_at_the_objective_or_else_the_last_attack(tried, credited):
    found = attribute(at(10), tried, aimed={"dump"})

    assert (found and (found.case_id, found.started_at)) == (credited and (credited[0], at(credited[1])))
