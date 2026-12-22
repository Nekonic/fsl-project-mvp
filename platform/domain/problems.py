from __future__ import annotations

import re
from collections.abc import Container, Mapping
from dataclasses import dataclass

from domain.missions import own_steps, step_errors
from domain.round_rules import ALLOWED_MATCHUPS, Matchup, Side
from domain.types import FieldError

PROBLEM_FIELDS = ("wargame", "side", "title", "summary", "body", "published")
STORED_STAMPS = ("id", "revision", "author", "updated")
ROUND_FIELDS = ("time_limit_s", "bot_steps", "missions")
ATTACK_SEATS = frozenset({Side.ATTACK, Side.BOTH})
SEAT_OF_ONE_MATCHUP = {Matchup.ATK_VS_BOT.value: Side.ATTACK.value, Matchup.DEF_VS_BOT.value: Side.DEFENCE.value}
TITLE_MAX = 200
SUMMARY_MAX = 60
BODY_MAX = 500
TEXT_FIELDS = ("title", "summary", "body")
TEXT_MAX = {"summary": SUMMARY_MAX, "body": BODY_MAX}
SCREEN_WORDS = (
    ("정상 사용자", "정상 고객"), ("정상 회원", "정상 고객"), ("AI 공격자", "공격 Agent"), ("AI 방어자", "방어 Agent"),
    ("AI 관제 요원", "방어 Agent"), ("방어 봇", "방어 Agent"), ("공격 봇", "공격 Agent"), ("경보", "알림"),
    ("SQL 삽입", "SQL 인젝션"),
)
TEXT_SLOP = (
    ("text_heading", re.compile(r"^[ \t]*(#{1,6}[ \t].*|\[[^\]\n]+\])[ \t]*$", re.MULTILINE)),
    ("text_bare_geot", re.compile(r"[가-힣]+ 것[가-힣]*")),
    ("text_hadoe", re.compile(r"[가-힣]+하되(?![가-힣])")),
    ("text_middle_dot", re.compile(r"\S*[·ㆍ]\S*")),
    ("text_number_word", re.compile(
        r"(?<![가-힣0-9])(?:열(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉)?|한|두|세|네|다섯|여섯|일곱|여덟|아홉|스무|스물)"
        r"(?:\s*(?:개|가지|곳|명|건)|\s+대)"
        r"(?=(?:의|을|를|이|가|은|는|와|과|로|으로|에|에서|에게|만|도|씩|뿐|째|까지|부터|입니다|이고|이며|이면|이나)*(?![가-힣]))")),
)


@dataclass(frozen=True)
class WargameCatalog:
    steps: frozenset[str] = frozenset()
    takes_loot: bool = False


def validate_problem(doc: object, catalog: Mapping[str, WargameCatalog],
                     unchecked: frozenset[str] = frozenset()) -> list[FieldError]:
    if not isinstance(doc, Mapping):
        return [FieldError("", "not_an_object")]
    problem = doc.get("problem")
    if not isinstance(problem, Mapping):
        return [FieldError("problem", "required")]

    errors = _problem(problem, catalog, unchecked)
    wargame = catalog.get(problem["wargame"]) if _named_in(problem.get("wargame"), catalog) else None

    setup = doc.get("round")
    if setup is None:
        errors.append(FieldError("round", "required"))
    elif not isinstance(setup, Mapping):
        errors.append(FieldError("round", "not_an_object"))
    else:
        errors.extend(_round(setup, wargame, problem.get("side"), problem.get("published") is True))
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


def seat_before_matchups_removed(side: object, matchups: object, missions: object) -> tuple[object, object]:
    played = matchups if isinstance(matchups, list) else []
    if side == Side.BOTH and len(played) == 1 and played[0] in SEAT_OF_ONE_MATCHUP:
        side = SEAT_OF_ONE_MATCHUP[played[0]]
    if side == Side.DEFENCE and missions:
        missions = None
    return side, missions


def seats_attack(side: object) -> bool:
    return side in tuple(Side) and Side(side) in ATTACK_SEATS


def _problem(problem: Mapping, catalog: Mapping[str, WargameCatalog], unchecked: frozenset[str]) -> list[FieldError]:
    errors = unknown_fields(problem, PROBLEM_FIELDS + STORED_STAMPS, "problem", PROBLEM_FIELDS)
    if problem.get("side") not in tuple(Side):
        errors.append(FieldError("problem.side", "not_a_choice", (("choices", tuple(Side)),)))
    offered = catalog.keys() - unchecked if problem.get("published") is True else catalog.keys()
    if not _named_in(problem.get("wargame"), offered):
        refused = "wargame_not_checked" if _named_in(problem.get("wargame"), unchecked) else "unknown_wargame"
        errors.append(FieldError("problem.wargame", refused, allowed(offered)))
    if not _text(problem.get("title")):
        errors.append(FieldError("problem.title", "required"))
    elif len(problem["title"]) > TITLE_MAX:
        errors.append(FieldError("problem.title", "max_length", (("max", TITLE_MAX),)))
    for name in ("summary", "body"):
        if name in problem and not isinstance(problem[name], str):
            errors.append(FieldError(f"problem.{name}", "not_a_text"))
        elif problem.get("published") is True and not _text(problem.get(name)):
            errors.append(FieldError(f"problem.{name}", "required"))
    if "published" in problem and type(problem["published"]) is not bool:
        errors.append(FieldError("problem.published", "not_a_boolean"))
    for name in TEXT_FIELDS:
        if isinstance(problem.get(name), str):
            errors.extend(text_errors(f"problem.{name}", problem[name], TEXT_MAX.get(name)))
    return errors


def text_errors(path: str, text: str, most: int | None) -> list[FieldError]:
    errors = [FieldError(path, code, (("phrase", found.group(0).strip()),))
              for code, pattern in TEXT_SLOP for found in (pattern.search(text),) if found]
    errors += [FieldError(path, "text_screen_word", (("word", word), ("screen", screen)))
               for word, screen in SCREEN_WORDS if word in text]
    if most is not None and len(text.strip()) > most:
        errors.append(FieldError(path, "text_too_long", (("max", most), ("length", len(text.strip())))))
    return errors


def _round(setup: Mapping, wargame: WargameCatalog | None, side: object, published: bool) -> list[FieldError]:
    errors = unknown_fields(setup, ROUND_FIELDS, "round")
    errors.extend(_bot_steps(setup, wargame, published))
    missions = setup.get("missions")
    if missions is not None:
        errors.extend(step_errors(missions, "round.missions", wargame.takes_loot if wargame else True))
        if own_steps(missions) and side in tuple(Side) and not seats_attack(side):
            errors.append(FieldError("round.missions", "missions_need_attack_seat"))
    if setup.get("time_limit_s") is not None and not _positive(setup["time_limit_s"]):
        errors.append(FieldError("round.time_limit_s", "not_a_positive_integer"))
    return errors


def _bot_steps(setup: Mapping, wargame: WargameCatalog | None, published: bool) -> list[FieldError]:
    steps = setup.get("bot_steps", [])
    if not isinstance(steps, list) or not all(isinstance(step, str) for step in steps):
        return [FieldError("round.bot_steps", "not_a_text_list")]
    errors = [FieldError(f"round.bot_steps[{index}]", "unknown_step", allowed(wargame.steps))
              for index, step in enumerate(steps) if wargame is not None and step not in wargame.steps]
    if published and not steps:
        errors.append(FieldError("round.bot_steps", "required"))
    return errors


def _named_in(value: object, names: Container[str]) -> bool:
    return isinstance(value, str) and value in names


def _positive(value: object) -> bool:
    return type(value) is int and value > 0


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())
