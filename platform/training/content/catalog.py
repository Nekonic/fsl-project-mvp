from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from cr.config import SITE_PORT, SITE_PORTS, site_name
from cr.errors import ServerError
from domain.problems import WargameCatalog
from domain.traffic import TrafficRefused, checked, limit_burst_floor, limit_floor
from domain.wargames import (
    JUDGE_PARAMETERS,
    RESET,
    aimed_at,
    benign_names,
    document_errors,
    judge_files_of,
    round_cases,
)

PROBES = Path("wargames") / "{wargame}" / "probes" / "manifest.json"
CUSTOMER_TRAFFIC = Path(__file__).resolve().parents[1] / "traffic" / "customers.yaml"
OBJECTIVE_DEFAULTS = {"values_any": {"min_matched": 1}, "values_all": {"coverage": 1.0}}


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
    name: str
    version: int
    document: Mapping[str, Any]
    cases: tuple[Case, ...]
    objectives: tuple[Objective, ...]
    probes: Probes | None
    benign_requests: tuple[str, ...] = ()
    limit_floor_rpm: int | None = None
    limit_floor_burst: int | None = None
    missions: tuple[dict[str, Any], ...] = ()
    target_image: str = ""
    port: int = SITE_PORT
    ids_rules: str = ""
    judge_files: tuple[str, ...] = ()
    lead: str = ""
    about: str = ""

    @property
    def host(self) -> str:
        return site_name(self.id)

    @property
    def takes_loot(self) -> bool:
        return RESET in self.judge_files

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
        return RESET in self.judge_files

    @property
    def benign_cases(self) -> tuple[str, ...]:
        return self.benign_requests

    @property
    def round_cases(self) -> list[dict[str, Any]]:
        return round_cases(self.document)

    def case(self, name: str) -> Case | None:
        return next((case for case in self.cases if case.name == name), None)

    def for_validation(self) -> WargameCatalog:
        return WargameCatalog(takes_loot=self.takes_loot)


def built(wargame_id: str, version: int, document: Mapping[str, Any], source: Path, name: str = "",
          lead: str = "", about: str = "") -> Wargame:
    broken = document_errors(document, SITE_PORTS)
    if broken:
        raise CatalogBroken(f"{wargame_id} version {version}: "
                            + ", ".join(f"{error.path} {error.code}" for error in broken))
    benign = benign_names(document)
    floor = customer_traffic() if benign else None
    return Wargame(
        id=wargame_id, name=name, lead=lead, about=about, version=version, document=document,
        cases=tuple(case_of(entry) for entry in round_cases(document)),
        objectives=objectives_of(document), probes=read_probes(Path(source) / str(PROBES).format(wargame=wargame_id)),
        benign_requests=benign,
        limit_floor_rpm=limit_floor(floor) if floor else None,
        limit_floor_burst=limit_burst_floor(floor) if floor else None,
        missions=tuple({"key": step["key"], "name": step["name"], "check": step["check"]}
                       for step in document.get("missions") or ()),
        target_image=str(document["image"]).strip(), port=int(document.get("port", SITE_PORT)),
        ids_rules=str(document.get("ids_rules") or ""), judge_files=judge_files_of(document),
    )


def case_of(entry: Mapping[str, Any]) -> Case:
    return Case(name=entry["name"], malicious=bool(entry["malicious"]), tool_case="tool" in entry,
                expect=entry.get("expect"), title=str(entry.get("title") or entry["name"]))


def objectives_of(document: Mapping[str, Any]) -> tuple[Objective, ...]:
    aimed = aimed_at(document)
    found = []
    for objective in document["objectives"]:
        judge = objective["judge"]
        rule = {"judge": judge, **OBJECTIVE_DEFAULTS.get(judge, {}),
                **{name: objective[name] for name in JUDGE_PARAMETERS.values() if name in objective}}
        if aimed[objective["key"]]:
            rule["cases"] = list(aimed[objective["key"]])
        found.append(Objective(key=objective["key"], name=objective["name"], rule=rule))
    return tuple(found)


def loaded(path: Path) -> Any:
    if not path.is_file():
        raise CatalogBroken(f"{path} is missing")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def customer_traffic(path: Path = CUSTOMER_TRAFFIC) -> dict[str, Any]:
    try:
        return checked(loaded(path))
    except TrafficRefused as refused:
        raise CatalogBroken(f"{path}: {refused}") from None


def read_probes(manifest: Path) -> Probes | None:
    if not manifest.is_file():
        return None
    try:
        declared = json.loads(manifest.read_text(encoding="utf-8"))
        return Probes(image=declared["image"], recorded_at=declared["recorded_at"],
                      cases=dict(declared.get("cases") or {}))
    except (KeyError, TypeError, ValueError) as broken:
        raise CatalogBroken(f"{manifest} is malformed: {broken!r}") from broken
