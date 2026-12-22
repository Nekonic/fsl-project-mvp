from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class Matchup(StrEnum):
    PVP = "pvp"
    DEF_VS_BOT = "def_vs_bot"
    ATK_VS_BOT = "atk_vs_bot"
    SANDBOX = "sandbox"


class Phase(StrEnum):
    CREATED = "created"
    STARTING = "starting"
    RUNNING = "running"
    ENDED = "ended"


class Side(StrEnum):
    ATTACK = "attack"
    DEFENCE = "defence"
    BOTH = "both"


HUMAN, BOT = "human", "bot"

PLAYERS = {
    Matchup.PVP: {Side.ATTACK: HUMAN, Side.DEFENCE: HUMAN},
    Matchup.DEF_VS_BOT: {Side.ATTACK: BOT, Side.DEFENCE: HUMAN},
    Matchup.ATK_VS_BOT: {Side.ATTACK: HUMAN, Side.DEFENCE: BOT},
    Matchup.SANDBOX: {Side.ATTACK: HUMAN, Side.DEFENCE: HUMAN},
}

WARGAME_MATCHUPS = (Matchup.PVP, Matchup.SANDBOX)
ONE_PLAYER_BOTH_SEATS = frozenset({Matchup.SANDBOX})

ALLOWED_MATCHUPS = {
    Side.ATTACK: frozenset({Matchup.ATK_VS_BOT}),
    Side.DEFENCE: frozenset({Matchup.DEF_VS_BOT}),
    Side.BOTH: frozenset({Matchup.DEF_VS_BOT, Matchup.ATK_VS_BOT}),
}

TIME_LIMIT = "time_limit"
ALL_OBJECTIVES_LOST = "all_objectives_lost"
ORIGINS_SPENT = "origins_spent"
DEFENDER_FAILED = "defender_failed"
AUTOMATIC_REASONS = (TIME_LIMIT, DEFENDER_FAILED, ALL_OBJECTIVES_LOST, ORIGINS_SPENT)
BOT_FAILED = "bot_failed"
MANUAL_REASONS = ("ended_by_operator", "forfeit_attack", "forfeit_defence", "allocation_expired")
END_REASONS = AUTOMATIC_REASONS + MANUAL_REASONS + (BOT_FAILED,)


def plays_a_problem(matchup: str) -> bool:
    return Matchup(matchup) not in WARGAME_MATCHUPS


def one_player_holds_both_seats(matchup: str) -> bool:
    return Matchup(matchup) in ONE_PLAYER_BOTH_SEATS


@dataclass(frozen=True)
class RoundState:
    phase: Phase
    now: datetime
    started_at: datetime | None = None
    time_limit_s: int | None = None
    objectives_total: int = 0
    objectives_lost: int = 0
    origins_total: int = 0
    origins_left: int = 0
    benign_passes: int = 0
    benign_listed: bool = True
    defender_mistakes: int = 0
    defender_counted: bool = False
    third_mistake_at: datetime | None = None
    origins_spent_at: datetime | None = None


@dataclass(frozen=True)
class AllocationState:
    objective_fallen: bool
    secret_rotates: bool = False


def may_end(state: RoundState) -> bool:
    return not state.benign_listed or state.benign_passes >= 1


def time_limit_at(state: RoundState) -> datetime | None:
    if state.time_limit_s is None or state.started_at is None:
        return None
    return state.started_at + timedelta(seconds=state.time_limit_s)


def failed_before(state: RoundState, at: datetime) -> bool:
    return (defender_failed(state.defender_mistakes, state.defender_counted)
            and state.third_mistake_at is not None and state.third_mistake_at < at)


def ended(state: RoundState) -> str | None:
    if state.phase != Phase.RUNNING:
        return None
    limit_at = time_limit_at(state)
    if limit_at is not None and state.now >= limit_at:
        return DEFENDER_FAILED if failed_before(state, limit_at) else TIME_LIMIT
    if defender_failed(state.defender_mistakes, state.defender_counted):
        return DEFENDER_FAILED
    if state.objectives_total and state.objectives_lost >= state.objectives_total:
        return ALL_OBJECTIVES_LOST
    if state.origins_total and state.origins_left == 0 and may_end(state):
        return ORIGINS_SPENT
    return None


def reached_at(reason: str, state: RoundState) -> datetime | None:
    if reason == TIME_LIMIT:
        return time_limit_at(state)
    if reason == ORIGINS_SPENT:
        return state.origins_spent_at
    return None


def final_reason(reason: str, state: RoundState) -> str:
    at = reached_at(reason, state)
    if at is not None and failed_before(state, at):
        return DEFENDER_FAILED
    return reason


MISTAKES_ALLOWED = 3
CUSTOMER_REFUSED = "customer_refused"
CUSTOMER_DENIED = "customer_denied"
REPLAY_REFUSED = "replay_refused"


def mistake_kinds(refused_requests: Sequence, customers_denied: Sequence) -> tuple[str, ...]:
    return tuple(kind for kind, found in ((CUSTOMER_DENIED, customers_denied), (REPLAY_REFUSED, refused_requests))
                 if found)


def mistakes_counted(matchup: str) -> bool:
    return PLAYERS[Matchup(matchup)][Side.DEFENCE] == HUMAN


def mistakes_left(count: int) -> int:
    return max(0, MISTAKES_ALLOWED - count)


def defender_failed(count: int, counted: bool) -> bool:
    return counted and count >= MISTAKES_ALLOWED


def may_start_scored(allocation_state: AllocationState) -> bool:
    return not allocation_state.objective_fallen or allocation_state.secret_rotates
