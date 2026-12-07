from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from domain.missions import step_errors
from domain.round_rules import ALLOWED_MATCHUPS, Matchup, Side, bot_sides
from domain.types import FieldError

PROBLEM_FIELDS = ("wargame", "side", "title", "summary", "body", "published")
STORED_STAMPS = ("id", "revision", "author", "updated")
ROUND_FIELDS = ("matchups", "posture", "probe_cases", "objectives", "traffic", "benign_every_s",
                "time_limit_s", "bot_steps", "cards", "missions")


@dataclass(frozen=True)
class CatalogCase:
    malicious: bool
    recorded: bool = False
    tool_case: bool = False


@dataclass(frozen=True)
class WargameCatalog:
    cases: Mapping[str, CatalogCase] = field(default_factory=dict)
    objectives: frozenset[str] = frozenset()
    steps: frozenset[str] = frozenset()
    cards: frozenset[str] = frozenset()
    takes_loot: bool = False


def validate_problem(doc: object, catalog: Mapping[str, WargameCatalog]) -> list[FieldError]:
    if not isinstance(doc, Mapping):
        return [FieldError("", "not_an_object")]
    problem = doc.get("problem")
    if not isinstance(problem, Mapping):
        return [FieldError("problem", "required")]

    errors = _problem(problem, catalog)
    wargame = catalog.get(problem["wargame"]) if _named_in(problem.get("wargame"), catalog) else None
    side = problem.get("side")

    setup = doc.get("round")
    if setup is None:
        errors.append(FieldError("round", "required"))
    elif not isinstance(setup, Mapping):
        errors.append(FieldError("round", "not_an_object"))
    else:
        errors.extend(_round(setup, wargame, side, problem.get("published") is True))
    return errors


def unknown_fields(given: Mapping, known: tuple[str, ...], at: str, shown: tuple[str, ...] | None = None) -> list[FieldError]:
    return [FieldError(f"{at}.{name}", "unknown_field", (("choices", shown or known),))
            for name in given if name not in known]


def allowed(values) -> tuple[tuple[str, object], ...]:
    return (("choices", tuple(sorted(values))),)


def matchups_for(side: object) -> tuple[str, ...]:
    sides = (side,) if side in tuple(Side) else tuple(Side)
    offered = set().union(*(ALLOWED_MATCHUPS[Side(one)] for one in sides))
    return tuple(matchup.value for matchup in Matchup if matchup in offered)


def _problem(problem: Mapping, catalog: Mapping[str, WargameCatalog]) -> list[FieldError]:
    errors = unknown_fields(problem, PROBLEM_FIELDS + STORED_STAMPS, "problem", PROBLEM_FIELDS)
    if problem.get("side") not in tuple(Side):
        errors.append(FieldError("problem.side", "not_a_choice", (("choices", tuple(Side)),)))
    if not _named_in(problem.get("wargame"), catalog):
        errors.append(FieldError("problem.wargame", "unknown_wargame", allowed(catalog)))
    if not _text(problem.get("title")):
        errors.append(FieldError("problem.title", "required"))
    for name in ("summary", "body"):
        if name in problem and not isinstance(problem[name], str):
            errors.append(FieldError(f"problem.{name}", "not_a_text"))
        elif problem.get("published") is True and not _text(problem.get(name)):
            errors.append(FieldError(f"problem.{name}", "required"))
    if "published" in problem and type(problem["published"]) is not bool:
        errors.append(FieldError("problem.published", "not_a_boolean"))
    return errors


def _round(setup: Mapping, wargame: WargameCatalog | None, side: object, published: bool) -> list[FieldError]:
    errors = unknown_fields(setup, ROUND_FIELDS, "round")
    matchups = setup.get("matchups")
    offered = matchups_for(side)
    if not isinstance(matchups, list) or not matchups:
        errors.append(FieldError("round.matchups", "required", (("choices", offered),)))
    else:
        for index, matchup in enumerate(matchups):
            at = f"round.matchups[{index}]"
            if matchup not in tuple(Matchup):
                errors.append(FieldError(at, "not_a_choice", (("choices", offered),)))
            elif side in tuple(Side) and matchup not in offered:
                errors.append(FieldError(at, "matchup_not_allowed", (("side", str(side)), ("choices", offered))))

    errors.extend(_listed(setup, "probe_cases", wargame, _probe_case, _probe_choices))
    errors.extend(_listed(setup, "objectives", wargame, _objective, lambda found: found.objectives))
    errors.extend(_listed(setup, "bot_steps", wargame, _step, lambda found: found.steps))
    errors.extend(_listed(setup, "cards", wargame, _card, lambda found: found.cards))
    if setup.get("missions") is not None:
        errors.extend(step_errors(setup["missions"], "round.missions", wargame.takes_loot if wargame else True))
    if published:
        errors.extend(_bot_seats(setup))

    if "benign_every_s" in setup and not _positive(setup["benign_every_s"]):
        errors.append(FieldError("round.benign_every_s", "not_a_positive_integer"))
    if setup.get("time_limit_s") is not None and not _positive(setup["time_limit_s"]):
        errors.append(FieldError("round.time_limit_s", "not_a_positive_integer"))
    return errors


def _bot_seats(setup: Mapping) -> list[FieldError]:
    matchups = setup.get("matchups")
    played = [matchup for matchup in matchups if matchup in tuple(Matchup)] if isinstance(matchups, list) else []
    seats = {side for matchup in played for side in bot_sides(matchup)}
    errors = []
    if seats and not setup.get("bot_steps"):
        errors.append(FieldError("round.bot_steps", "required"))
    if Side.ATTACK.value in seats and not setup.get("cards"):
        errors.append(FieldError("round.cards", "cards_missing"))
    return errors


def _listed(setup: Mapping, name: str, wargame: WargameCatalog | None, each, offered) -> list[FieldError]:
    values = setup.get(name, [])
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        return [FieldError(f"round.{name}", "not_a_text_list")]
    if wargame is None:
        return []
    return [
        FieldError(f"round.{name}[{index}]", code, allowed(offered(wargame)))
        for index, value in enumerate(values)
        if (code := each(value, wargame))
    ]


def _probe_case(case_id: str, wargame: WargameCatalog) -> str | None:
    case = wargame.cases.get(case_id)
    if case is None:
        return "unknown_case"
    if not case.malicious:
        return "not_malicious"
    if not case.recorded:
        return "not_recorded"
    return None


def _probe_choices(wargame: WargameCatalog) -> tuple[str, ...]:
    return tuple(name for name, case in wargame.cases.items() if case.malicious and case.recorded)


def _objective(key: str, wargame: WargameCatalog) -> str | None:
    return None if key in wargame.objectives else "unknown_objective"


def _step(step_id: str, wargame: WargameCatalog) -> str | None:
    return None if step_id in wargame.steps else "unknown_step"


def _card(card_id: str, wargame: WargameCatalog) -> str | None:
    return None if card_id in wargame.cards else "unknown_card"


def _named_in(value: object, names: Mapping) -> bool:
    return isinstance(value, str) and value in names


def _positive(value: object) -> bool:
    return type(value) is int and value > 0


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())
