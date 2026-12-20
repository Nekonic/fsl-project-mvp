from datetime import datetime, timedelta, timezone
from itertools import product

from domain.round_rules import (
    ALL_OBJECTIVES_LOST,
    AUTOMATIC_REASONS,
    DEFENDER_FAILED,
    MISTAKES_ALLOWED,
    ORIGINS_SPENT,
    TIME_LIMIT,
    Phase,
    RoundState,
    ended,
    final_reason,
)

ZERO = datetime(2026, 12, 20, tzinfo=timezone.utc)
LIMIT_S = 10


def at(seconds):
    return None if seconds is None else ZERO + timedelta(seconds=seconds)


def grid(phases=(Phase.CREATED, Phase.STARTING, Phase.RUNNING, Phase.ENDED)):
    for (phase, limit, now, mistakes, counted, third, (total, lost), (origins, left), (listed, passes),
         spent) in product(phases, (None, LIMIT_S), (5, LIMIT_S, 20), (0, 2, 3, 4), (False, True),
                           (None, 4, LIMIT_S, 15), ((0, 0), (2, 1), (2, 2)), ((0, 0), (2, 0), (2, 1)),
                           ((False, 0), (True, 0), (True, 1)), (None, 8, 12)):
        yield RoundState(phase=phase, now=at(now), started_at=ZERO, time_limit_s=limit, objectives_total=total,
                         objectives_lost=lost, origins_total=origins, origins_left=left, benign_passes=passes,
                         benign_listed=listed, defender_mistakes=mistakes, defender_counted=counted,
                         third_mistake_at=at(third), origins_spent_at=at(spent))


RUNNING = tuple(grid((Phase.RUNNING,)))


def limit_reached(state):
    return state.time_limit_s is not None and state.now >= state.started_at + timedelta(seconds=state.time_limit_s)


def third_mistake_counts(state):
    return state.defender_counted and state.defender_mistakes >= MISTAKES_ALLOWED


def reached(reason, state):
    if reason == TIME_LIMIT and state.time_limit_s is not None:
        return state.started_at + timedelta(seconds=state.time_limit_s)
    if reason == ORIGINS_SPENT:
        return state.origins_spent_at
    return None


def came_before(state, moment):
    return third_mistake_counts(state) and state.third_mistake_at is not None and state.third_mistake_at < moment


def test_only_a_running_round_ends():
    assert [state for state in grid((Phase.CREATED, Phase.STARTING, Phase.ENDED)) if ended(state) is not None] == []


def test_a_round_ends_as_defender_failed_only_on_a_counted_defender_s_third_mistake():
    assert [state for state in RUNNING if ended(state) == DEFENDER_FAILED and not third_mistake_counts(state)] == []


def test_an_ai_defender_s_mistakes_never_end_the_round_or_change_its_reason():
    uncounted = [state for state in RUNNING if not state.defender_counted]

    assert uncounted
    assert [state for state in uncounted if ended(state) == DEFENDER_FAILED] == []
    assert [(state, reason) for state in uncounted for reason in AUTOMATIC_REASONS
            if final_reason(reason, state) != reason] == []


def test_the_third_mistake_ends_the_round_first_while_the_time_limit_is_ahead():
    failing = [state for state in RUNNING if third_mistake_counts(state) and not limit_reached(state)]

    assert failing
    assert [state for state in failing if ended(state) != DEFENDER_FAILED] == []


def test_a_reached_time_limit_ends_the_round_as_defender_failed_only_when_the_third_mistake_came_before_it():
    at_the_limit = [state for state in RUNNING if limit_reached(state)]

    assert at_the_limit
    assert [state for state in at_the_limit if ended(state) != (
        DEFENDER_FAILED if came_before(state, state.started_at + timedelta(seconds=LIMIT_S)) else TIME_LIMIT)] == []


def test_all_objectives_lost_ends_the_round_only_when_every_objective_is_lost():
    assert [state for state in RUNNING if ended(state) == ALL_OBJECTIVES_LOST
            and not (state.objectives_total and state.objectives_lost >= state.objectives_total)] == []


def test_spent_origins_end_the_round_only_after_a_benign_pass_when_the_wargame_lists_benign_requests():
    assert [state for state in RUNNING if ended(state) == ORIGINS_SPENT and not (
        state.origins_total and state.origins_left == 0
        and (not state.benign_listed or state.benign_passes >= 1))] == []


def test_a_running_round_ends_exactly_when_one_of_the_end_conditions_holds():
    def holds(state):
        return (limit_reached(state) or third_mistake_counts(state)
                or bool(state.objectives_total and state.objectives_lost >= state.objectives_total)
                or bool(state.origins_total and state.origins_left == 0
                        and (not state.benign_listed or state.benign_passes >= 1)))

    assert [state for state in RUNNING if (ended(state) is not None) != holds(state)] == []


def test_a_reason_reached_after_the_third_mistake_turns_into_defender_failed_and_stays_so():
    for state, reason in product(RUNNING, AUTOMATIC_REASONS):
        final = final_reason(reason, state)
        moment = reached(reason, state)

        assert final in (reason, DEFENDER_FAILED)
        assert (final == DEFENDER_FAILED) == (reason == DEFENDER_FAILED or (
            moment is not None and came_before(state, moment))), (state, reason)
        assert final_reason(final, state) == final
