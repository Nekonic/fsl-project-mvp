from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from cr import errors
from sandbox.runner import Runner
from sandbox.stack_plan import SITE_ROLE
from scoring import effect, loot
from training.models import Round

RESET, CHECK = "reset", "check"
VALUES_ANY, VALUES_ACCOUNT, VALUES_ALL = "values_any", "values_account", "values_all"
VALUE_JUDGES = (VALUES_ANY, VALUES_ACCOUNT, VALUES_ALL)
PLACEHOLDER = "*"

Reach = Callable[[str], Runner]


def declared(found: Round) -> list[dict[str, Any]]:
    return list(found.snapshot.get("objectives") or [])


def tiers(found: Round) -> dict[str, list[dict[str, Any]]]:
    return {"tiers": [{"key": tier["key"], "name": tier["name"], **tier["rule"]}
                      for tier in declared(found)]}


def judge_files(wargame: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(wargame.get("judge_files") or ())


def judged_by_files(found: Round) -> tuple[str, ...]:
    return judge_files(found.snapshot["wargame"])


def judge_of(tier: Mapping[str, Any]) -> str | None:
    return (tier.get("rule") or {}).get("judge")


def by_loot(found: Round, tier: Mapping[str, Any]) -> bool:
    return judge_of(tier) in VALUE_JUDGES


def takes_loot(found: Round) -> bool:
    return RESET in judged_by_files(found)


def observes(found: Round) -> bool:
    return CHECK in judged_by_files(found)


def checked_names(objectives: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {tier["rule"]["check"]: tier for tier in objectives if judge_of(tier) == CHECK}


def values_of(found: Round) -> Any:
    return found.baseline.get("values") if isinstance(found.baseline, dict) else None


def fallen_at_start(found: Round) -> frozenset[str]:
    if not isinstance(found.baseline, dict):
        return frozenset()
    return frozenset(found.baseline.get("fallen") or ())


def judge_baseline(judged: Sequence[str], objectives: Sequence[Mapping[str, Any]], reach: Reach | None) -> dict:
    if reach is None:
        raise errors.Unavailable(code="ground_truth_unavailable")
    inside = reach(SITE_ROLE)
    values = loot.reset_values(inside) if RESET in judged else {}
    unnamed = sorted({str(tier["rule"]["account"]) for tier in objectives
                      if judge_of(tier) == VALUES_ACCOUNT and str(tier["rule"]["account"]) not in values})
    if unnamed:
        raise loot.GroundTruthUnavailable(f"reset printed no value for {', '.join(unnamed)}")
    fallen = [one.objective for one in effect.lost(inside, checked_names(objectives))] if CHECK in judged else []
    return {"values": values, "fallen": sorted(fallen)}


JUDGE_PATHS = {RESET: loot.RESET, CHECK: effect.CHECK}


def judge_file_stat(name: str, reach: Reach) -> loot.FileStat:
    return loot.stat_of(JUDGE_PATHS[name], reach(SITE_ROLE))


def lost_now(objectives: Sequence[Mapping[str, Any]], reach: Reach) -> list[str]:
    named = checked_names(objectives)
    return [named[one.objective]["key"] for one in effect.lost(reach(SITE_ROLE), named)]


def takes(rule: Mapping[str, Any], text: str, values: Mapping[str, str]) -> bool:
    truth = dict(values)
    fired, _ = loot.tiers_fired({"tiers": [dict(rule)]}, loot.matched(text, truth), truth)
    return bool(fired)


def ground_truth(wargame: Mapping[str, Any], reach: Reach | None = None,
                 objectives: Sequence[Mapping[str, Any]] = ()) -> dict:
    return judge_baseline(judge_files(wargame), objectives, reach)


def take_baseline(found: Round, reach: Reach | None = None) -> dict:
    baseline = ground_truth(found.snapshot["wargame"], reach, declared(found))
    found.baseline = baseline
    found.save(update_fields=["baseline"])
    return baseline


def variants(value: str) -> set[str]:
    escaped = json.dumps(value)[1:-1]
    return {value, urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value), escaped,
            escaped.replace("/", "\\/")} - {""}


def redact(text: str, truth: Mapping[str, Any]) -> str:
    hidden = {variant for value in truth.values() if isinstance(value, str) and value for variant in variants(value)}
    for variant in sorted(hidden, key=len, reverse=True):
        text = text.replace(variant, PLACEHOLDER * len(variant))
    return text
