from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from cr.config import SITE_PORT, WARGAME_ID, in_number_order, site_name, site_port
from cr.errors import ServerError
from domain.missions import step_errors
from domain.problems import WargameCatalog
from domain.traffic import limit_burst_floor, limit_floor
from training.attack.cases import load_cases

WARGAMES = "wargames"
CASES = "cases"
DECLARED = "wargame.yaml"
FIELDS = ("id", "title", "image", "case_file", "default_traffic")
LOOT_VERIFIED = "loot_verified"
OBJECTIVE_MODELS = (LOOT_VERIFIED, "effect_observed")
JUDGE_FILES = "judge_files"
RESET, CHECK = "reset", "check"
VALUES_ANY, VALUES_ACCOUNT, VALUES_ALL = "values_any", "values_account", "values_all"
JUDGES = {VALUES_ANY: RESET, VALUES_ACCOUNT: RESET, VALUES_ALL: RESET, CHECK: CHECK}
JUDGE_PARAMETERS = {VALUES_ANY: "min_matched", VALUES_ACCOUNT: "account", VALUES_ALL: "coverage", CHECK: "check"}
OLD_JUDGE_PARAMETERS = ("effect",)
TIER_FIELDS = ("key", "name")
MISSIONS = "missions.yaml"
SOURCES = ("wargame.yaml", "topology.yaml", "traffic.yaml", "objectives.yaml", MISSIONS, "probes/manifest.json")


class CatalogBroken(ServerError):
    pass


@dataclass(frozen=True)
class Case:
    name: str
    malicious: bool
    tool_case: bool
    expect: str | None = None
    title: str = ""

    @property
    def kind(self) -> str:
        return "tool" if self.tool_case else "http"


@dataclass(frozen=True)
class Objective:
    key: str
    name: str
    rule: dict[str, Any]


@dataclass(frozen=True)
class Probes:
    image: str
    recorded_at: str
    cases: dict[str, Any]


@dataclass(frozen=True)
class Wargame:
    id: str
    app: str
    title: str
    image: str
    host: str
    objective_model: str
    case_file: str
    default_traffic: str | None
    cases: tuple[Case, ...]
    objectives: tuple[Objective, ...]
    secret: dict[str, Any]
    traffic_profiles: tuple[str, ...]
    probes: Probes | None
    limit_floor_rpm: int | None = None
    limit_floor_burst: int | None = None
    missions: tuple[dict[str, Any], ...] = ()
    target_image: str = ""
    port: int = SITE_PORT
    ids_rules: str = ""
    judge_files: tuple[str, ...] = ()

    @property
    def takes_loot(self) -> bool:
        if self.judge_files:
            return RESET in self.judge_files
        return self.objective_model == LOOT_VERIFIED

    @property
    def public_url(self) -> str:
        return f"http://{self.host}"

    @property
    def hosts(self) -> tuple[str, ...]:
        return (self.host,)

    @property
    def recorded(self) -> frozenset[str]:
        return frozenset(self.probes.cases) if self.probes else frozenset()

    @property
    def secret_rotates(self) -> bool:
        if self.judge_files:
            return RESET in self.judge_files
        return bool(self.secret.get("rotate"))

    @property
    def benign_cases(self) -> tuple[str, ...]:
        return tuple(case.name for case in self.cases if not case.malicious and not case.tool_case)

    def case(self, name: str) -> Case | None:
        return next((case for case in self.cases if case.name == name), None)

    def for_validation(self) -> WargameCatalog:
        return WargameCatalog(takes_loot=self.takes_loot)


RECHECK_SECONDS = 5.0
_parsed: dict[tuple[str, str], tuple[float, str, Wargame]] = {}
_listed: dict[str, tuple[float, tuple[str, ...]]] = {}
_parsed_lock = threading.Lock()


def wargame_ids(root: Path) -> list[str]:
    with _parsed_lock:
        held = _listed.get(str(root))
    if held is not None and time.monotonic() - held[0] < RECHECK_SECONDS:
        return list(held[1])
    found = in_number_order(path.parent.name for path in (root / WARGAMES).glob(f"*/{DECLARED}"))
    with _parsed_lock:
        _listed[str(root)] = (time.monotonic(), tuple(found))
    return found


def wargames(root: Path) -> list[Wargame]:
    return [read(root, wargame_id) for wargame_id in wargame_ids(root)]


def sources_digest(root: Path, wargame_id: str) -> str:
    folder = root / WARGAMES / wargame_id
    digest = hashlib.sha256()
    for path in [folder / name for name in SOURCES] + sorted((root / CASES).glob("*.yaml")):
        digest.update(str(path).encode())
        digest.update(path.read_bytes() if path.is_file() else b"\0missing")
    return digest.hexdigest()


def read(root: Path, wargame_id: str) -> Wargame:
    key = (str(root), wargame_id)
    with _parsed_lock:
        held = _parsed.get(key)
    if held is not None and time.monotonic() - held[0] < RECHECK_SECONDS:
        return held[2]
    digest = sources_digest(root, wargame_id)
    wargame = held[2] if held is not None and held[1] == digest else parsed(root, wargame_id)
    with _parsed_lock:
        _parsed[key] = (time.monotonic(), digest, wargame)
    return wargame


def parsed(root: Path, wargame_id: str) -> Wargame:
    folder = root / WARGAMES / wargame_id
    declared = loaded(folder / DECLARED)
    if not isinstance(declared, dict):
        raise CatalogBroken(f"{folder / DECLARED} is not a mapping")
    missing = [name for name in FIELDS if name not in declared]
    if missing:
        raise CatalogBroken(f"{folder / DECLARED} lacks {', '.join(missing)}")
    if declared["id"] != wargame_id:
        raise CatalogBroken(f"{folder / DECLARED} names id {declared['id']!r} in folder {wargame_id!r}")
    if not WARGAME_ID.fullmatch(wargame_id):
        raise CatalogBroken(f"{folder / DECLARED} names id {wargame_id!r}; a wargame is numbered w1 to w50")
    judged = read_judge_files(folder / DECLARED, declared)
    if judged and "objective_model" in declared:
        raise CatalogBroken(f"{folder / DECLARED} names judge_files, so it names no objective_model")
    if not judged and declared.get("objective_model") not in OBJECTIVE_MODELS:
        raise CatalogBroken(f"{folder / DECLARED} objective_model must be one of {OBJECTIVE_MODELS}")
    objective_model = JUDGE_FILES if judged else declared["objective_model"]
    objectives = read_objectives(folder, judged)
    profiles = traffic_profiles(folder)
    if declared["default_traffic"] is not None and declared["default_traffic"] not in profiles:
        raise CatalogBroken(f"{folder / DECLARED} default_traffic {declared['default_traffic']!r} is not a profile")
    cases = read_cases(root / CASES / declared["case_file"])
    try:
        port = site_port(declared.get("port"))
    except ValueError as refused:
        raise CatalogBroken(f"{folder / DECLARED} {refused}") from None
    return Wargame(
        id=wargame_id, app=str(declared.get("app") or ""), title=str(declared["title"]), image=str(declared["image"]),
        host=site_name(wargame_id), objective_model=objective_model,
        case_file=declared["case_file"], default_traffic=declared["default_traffic"], cases=cases,
        objectives=objectives, secret={} if judged else read_secret(folder), traffic_profiles=profiles,
        probes=read_probes(folder),
        limit_floor_rpm=read_limit_floor(folder), limit_floor_burst=read_limit_burst_floor(folder),
        missions=read_missions(folder, RESET in judged if judged else objective_model == LOOT_VERIFIED),
        target_image=str(declared.get("target_image") or "").strip(), port=port,
        ids_rules=str(declared.get("ids_rules") or ""), judge_files=judged,
    )


def loaded(path: Path) -> Any:
    if not path.is_file():
        raise CatalogBroken(f"{path} is missing")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def has_customers(root: Path, wargame_id: str) -> bool:
    return (root / WARGAMES / wargame_id / "traffic.yaml").is_file()


def traffic_profiles(folder: Path) -> tuple[str, ...]:
    if not (folder / "traffic.yaml").is_file():
        return ()
    return tuple(sorted((loaded(folder / "traffic.yaml") or {}).get("profiles") or {}))


def read_limit_floor(folder: Path) -> int | None:
    if not (folder / "traffic.yaml").is_file():
        return None
    return limit_floor(loaded(folder / "traffic.yaml") or {})


def read_limit_burst_floor(folder: Path) -> int | None:
    if not (folder / "traffic.yaml").is_file():
        return None
    return limit_burst_floor(loaded(folder / "traffic.yaml") or {})


def read_judge_files(path: Path, declared: dict) -> tuple[str, ...]:
    given = declared.get("judge_files")
    if given is None:
        return ()
    if not isinstance(given, list) or not given or len(set(given)) != len(given) \
            or not all(one in (RESET, CHECK) for one in given):
        raise CatalogBroken(f"{path} judge_files must list reset, check or both, each once")
    return tuple(one for one in (RESET, CHECK) if one in given)


def read_objectives(folder: Path, judged: tuple[str, ...] = ()) -> tuple[Objective, ...]:
    path = folder / "objectives.yaml"
    tiers = (loaded(path) or {}).get("tiers") or []
    try:
        found = tuple(Objective(key=tier["key"], name=tier["name"],
                                rule={name: value for name, value in tier.items() if name not in TIER_FIELDS})
                      for tier in tiers)
    except (KeyError, TypeError, ValueError) as broken:
        raise CatalogBroken(f"{path} has a malformed tier: {broken!r}") from broken
    if not judged:
        if any("judge" in objective.rule for objective in found):
            raise CatalogBroken(f"{path} names a judge, which only a wargame with judge_files reads")
        return found
    judged_objectives = tuple(judged_objective(path, objective, judged) for objective in found)
    names = [objective.rule["check"] for objective in judged_objectives if objective.rule["judge"] == CHECK]
    if len(set(names)) != len(names):
        raise CatalogBroken(f"{path} names one check name for two objectives")
    return judged_objectives


def judged_objective(path: Path, objective: Objective, judged: tuple[str, ...]) -> Objective:
    judge = objective.rule.get("judge")
    if judge not in JUDGES:
        raise CatalogBroken(f"{path} {objective.key} judge must be one of {list(JUDGES)}")
    if JUDGES[judge] not in judged:
        raise CatalogBroken(f"{path} {objective.key} judge {judge} needs {JUDGES[judge]} in judge_files")
    foreign = [name for name in (*JUDGE_PARAMETERS.values(), *OLD_JUDGE_PARAMETERS)
               if name in objective.rule and name != JUDGE_PARAMETERS[judge]]
    if foreign:
        raise CatalogBroken(f"{path} {objective.key} names {', '.join(foreign)}, which judge {judge} does not read")
    rule = dict(objective.rule)
    if judge == VALUES_ANY:
        rule["min_matched"] = rule.get("min_matched", 1)
        if isinstance(rule["min_matched"], bool) or not isinstance(rule["min_matched"], int) \
                or rule["min_matched"] < 1:
            raise CatalogBroken(f"{path} {objective.key} min_matched must be a whole number from 1")
    elif judge == VALUES_ACCOUNT:
        if not isinstance(rule.get("account"), str) or not rule["account"]:
            raise CatalogBroken(f"{path} {objective.key} names no account")
    elif judge == VALUES_ALL:
        rule["coverage"] = rule.get("coverage", 1.0)
        if isinstance(rule["coverage"], bool) or not isinstance(rule["coverage"], (int, float)) \
                or not 0 < rule["coverage"] <= 1:
            raise CatalogBroken(f"{path} {objective.key} coverage must be above 0 and at most 1")
    elif not isinstance(rule.get("check"), str) or not rule["check"]:
        raise CatalogBroken(f"{path} {objective.key} names no check name")
    return Objective(key=objective.key, name=objective.name, rule=rule)


def read_missions(folder: Path, takes_loot: bool) -> tuple[dict[str, Any], ...]:
    if not (folder / MISSIONS).is_file():
        return ()
    steps = (loaded(folder / MISSIONS) or {}).get("steps") or []
    broken = step_errors(steps, "steps", takes_loot)
    if broken:
        raise CatalogBroken(f"{folder / MISSIONS}: " + ", ".join(f"{error.path} {error.code}" for error in broken))
    return tuple({"key": step["key"], "name": step["name"], "check": step["check"]} for step in steps)


def read_secret(folder: Path) -> dict[str, Any]:
    secret = (loaded(folder / "objectives.yaml") or {}).get("secret")
    if not isinstance(secret, dict) or not isinstance(secret.get("role"), str):
        raise CatalogBroken(f"{folder / 'objectives.yaml'} has no secret with the role that holds it")
    return dict(secret)


def read_cases(path: Path) -> tuple[Case, ...]:
    if not path.is_file():
        raise CatalogBroken(f"{path} is missing")
    cases = tuple(Case(name=case["name"], malicious=bool(case["malicious"]), tool_case=bool(case.get("tool")),
                       expect=case.get("expect"), title=str(case.get("title") or case["name"]))
                  for case in load_cases(path))
    names = [case.name for case in cases]
    if len(set(names)) != len(names):
        raise CatalogBroken(f"{path} names a case twice")
    if not any(not case.malicious for case in cases):
        raise CatalogBroken(f"{path} has no benign case")
    return cases


def read_probes(folder: Path) -> Probes | None:
    manifest = folder / "probes" / "manifest.json"
    if not manifest.is_file():
        return None
    try:
        declared = json.loads(manifest.read_text(encoding="utf-8"))
        return Probes(image=declared["image"], recorded_at=declared["recorded_at"],
                      cases=dict(declared.get("cases") or {}))
    except (KeyError, TypeError, ValueError) as broken:
        raise CatalogBroken(f"{manifest} is malformed: {broken!r}") from broken
