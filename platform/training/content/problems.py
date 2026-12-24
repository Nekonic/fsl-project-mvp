from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F, ProtectedError

from cr import errors
from domain.problems import ROUND_FIELDS, WargameCatalog, matchups_for, seat_before_matchups_removed, validate_problem
from domain.round_rules import WARGAME_MATCHUPS
from domain.wargames import ids_rule_errors
from sandbox.crs import before_the_crs_rules, editable, named_rule_engine, refusals, setup_without_its_version
from training.content import bot_catalog, catalog
from training.content import wargames as stored_wargames
from training.models import Problem, RoundSetup, Wargame, WargameVersion

DOCUMENT_KEYS = ("problem", "round", "start_posture")
PROBLEM_DEFAULTS = {"summary": "", "body": "", "published": False}
START_POSTURE_KEYS = ("suricata_rules", "waf_files")
FIRST_PROBLEM_SECONDS = 1800

logger = logging.getLogger(__name__)


def read_catalog() -> dict[str, catalog.Wargame]:
    return {wargame.id: wargame for wargame in stored_wargames.usable()}


def read_wargame(wargame_id: str) -> catalog.Wargame:
    return stored_wargames.read(wargame_id)


def wargame_shown(wargame_id: str) -> catalog.Wargame | None:
    try:
        return stored_wargames.read(wargame_id)
    except errors.Invalid:
        return None


def customer_traffic() -> dict[str, Any]:
    return catalog.customer_traffic()


def wargames() -> list[catalog.Wargame]:
    return stored_wargames.usable()


def wargames_shown_to(user) -> list[catalog.Wargame]:
    if user.is_staff:
        return wargames()
    played = set(published().values_list("wargame_id", flat=True))
    return [found for found in wargames() if found.id in played]


def wargame_ids() -> set[str]:
    return stored_wargames.usable_ids()


def wargame_held_until_commit(wargame_id: str) -> None:
    stored_wargames.held_until_commit(wargame_id, "wargame")


def forget_wargames() -> None:
    stored_wargames.forget()


def wargame_refusal(wargame_id: str) -> errors.Invalid:
    return stored_wargames.refusal(wargame_id, "wargame")


def snapshot_cases(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    if "cases" in snapshot:
        return [dict(case) for case in snapshot["cases"] or ()]
    wargame_id = (snapshot.get("wargame") or {}).get("id")
    held = read_catalog().get(wargame_id) if wargame_id else None
    return held.round_cases if held is not None else []


def snapshot_case_rows(snapshot: Mapping[str, Any]) -> tuple[catalog.Case, ...]:
    return tuple(catalog.case_of(case) for case in snapshot_cases(snapshot))


def case_titles(snapshot: Mapping[str, Any]) -> dict[str, str]:
    return {case["name"]: str(case.get("title") or case["name"]) for case in snapshot_cases(snapshot)}


def wargame_objectives(wargame_id: str) -> list[dict[str, str]]:
    return [{"key": tier.key, "name": tier.name} for tier in read_wargame(wargame_id).objectives]


def probes_of(snapshot: Mapping[str, Any]) -> tuple[Path, dict[str, Any]]:
    wargame = snapshot.get("wargame") or {}
    folder = stored_wargames.probes_folder(str(wargame.get("id")), int(wargame.get("version") or 0))
    return folder, stored_wargames.recorded_cases(folder)


def secret_rotates(wargame_id: str) -> bool:
    return read_wargame(wargame_id).secret_rotates


def waf_files() -> list[str]:
    return editable()


def published():
    return Problem.objects.filter(published=True)


def published_problem(problem_id: int) -> Problem:
    found = published().filter(pk=problem_id).first()
    if found is None:
        raise errors.NotFound(code="unknown_problem")
    return found


def problems():
    return Problem.objects.all()


def sets_rule_engine(found: Problem) -> bool:
    return named_rule_engine((found.start_posture or {}).get("waf_files") or {}) is not None


def problem(problem_id: int) -> Problem:
    found = Problem.objects.filter(pk=problem_id).first()
    if found is None:
        raise errors.NotFound(code="unknown_problem")
    return found


def setup_document(setup: RoundSetup | None) -> dict | None:
    if setup is None:
        return None
    return {"time_limit_s": setup.time_limit_s, "bot_steps": setup.bot_steps, "missions": setup.missions}


def matchups_of(found: Problem) -> list[str]:
    return list(matchups_for(found.side))


def setup_of(found: Problem) -> RoundSetup | None:
    return RoundSetup.objects.filter(problem=found).first()


def exported(found: Problem) -> dict:
    return {
        "problem": {"wargame": found.wargame_id, "side": found.side, "title": found.title,
                    "summary": found.summary, "body": found.body, "published": found.published},
        "round": setup_document(setup_of(found)),
        "start_posture": found.start_posture,
    }


def document(found: Problem) -> dict:
    shown = exported(found)
    shown["problem"] = {"id": found.pk, **shown["problem"], "revision": found.revision,
                        "author": found.author.username if found.author else (found.author_name or None),
                        "updated": found.updated}
    return shown


def export(problem_id: int) -> dict:
    return exported(problem(problem_id))


def known_wargames(unchecked: frozenset[str]) -> dict[str, WargameCatalog]:
    steps = bot_catalog.step_ids()
    return {**{key: WargameCatalog(steps=steps, takes_loot=True) for key in unchecked},
            **{key: replace(value.for_validation(), steps=steps) for key, value in read_catalog().items()}}


def validate(doc: object) -> list[errors.FieldError]:
    if not isinstance(doc, Mapping):
        return [errors.FieldError(path="", code="not_an_object")]
    unchecked = stored_wargames.unchecked_ids()
    found = list(stored_wargames.shown_errors(validate_problem(doc, known_wargames(unchecked), unchecked)))
    found += [errors.FieldError(path=key, code="unknown_field", params={"choices": list(DOCUMENT_KEYS)})
              for key in doc if key not in DOCUMENT_KEYS]
    return found + start_posture_errors(doc.get("start_posture"))


def start_posture_errors(given: object) -> list[errors.FieldError]:
    if given is None:
        return []
    if not isinstance(given, Mapping):
        return [errors.FieldError(path="start_posture", code="not_an_object")]
    found = [errors.FieldError(path=f"start_posture.{key}", code="unknown_field",
                               params={"choices": list(START_POSTURE_KEYS)})
             for key in given if key not in START_POSTURE_KEYS]
    found += stored_wargames.shown_errors(ids_rule_errors(given.get("suricata_rules", ""),
                                                          "start_posture.suricata_rules"))
    files = given.get("waf_files", {})
    unread = refusals(files)
    found += [errors.FieldError(path="start_posture.waf_files" + (f".{one['file']}" if one["file"] else ""),
                                code="crs_refused", line=one["line"], params={"message": one["message"]})
              for one in unread]
    if not unread and (setup := setup_without_its_version(files)):
        found.append(errors.FieldError(path=f"start_posture.waf_files.{setup}", code="crs_setup_replaced",
                                       params={"file": before_the_crs_rules()}))
    return found


def validated(doc: object) -> None:
    found = validate(doc)
    if found:
        raise errors.Invalid(errors=tuple(found))


def save_document(doc: Mapping, base_revision: object = None, *, problem_id: int | None = None,
                  author=None) -> Problem:
    doc = {key: value for key, value in doc.items() if key != "base_revision"} if isinstance(doc, Mapping) else doc
    expected = stored_wargames.revision_given(base_revision) if problem_id is not None else None
    validated(doc)
    with transaction.atomic():
        stored_wargames.held_until_commit(doc["problem"]["wargame"], "problem.wargame",
                                          needs_passed=doc["problem"].get("published", False))
        if problem_id is None:
            found = Problem(author=author, author_name=author.username if author else "")
        else:
            moved = Problem.objects.filter(pk=problem_id, revision=expected).update(revision=F("revision") + 1)
            found = Problem.objects.filter(pk=problem_id).first()
            if found is None:
                raise errors.NotFound(code="unknown_problem")
            if not moved:
                raise errors.Conflict(code="stale_revision", params={"current_revision": found.revision})
        written(found, doc)
    return found


def import_document(doc: Mapping, author=None) -> Problem:
    return save_document(unpublished(without_removed_round_keys(without_posture_names(without_kind(doc)))),
                         author=author)


def first_problem(version: WargameVersion) -> None:
    found = version.wargame
    docker = stored_wargames.docker_of(version.document)
    if docker is None or found.first_problem_settled or docker != stored_wargames.docker_of(
            stored_wargames.latest(found).document):
        return
    try:
        if not Problem.objects.filter(wargame=found).exists():
            save_document({"problem": {"wargame": found.pk, "side": "defence", "title": found.name,
                                       "summary": found.lead, "body": found.about, "published": True},
                           "round": {"time_limit_s": FIRST_PROBLEM_SECONDS,
                                     "bot_steps": sorted(bot_catalog.step_ids()), "missions": None},
                           "start_posture": None}, author=version.author)
    except Exception:
        logger.exception("%s passed its first check and its first problem was not published", found.pk)
        return
    Wargame.objects.filter(pk=found.pk).update(first_problem_settled=True)


def unpublished(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("problem"), Mapping):
        return doc
    return {**doc, "problem": {**doc["problem"], "published": False}}


def without_kind(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("problem"), Mapping):
        return doc
    return {**doc, "problem": {key: value for key, value in doc["problem"].items() if key != "kind"}}


def without_posture_names(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping):
        return doc
    start, setup = doc.get("start_posture"), doc.get("round")
    named = start.get("name") if isinstance(start, Mapping) else None
    kept = dict(doc)
    if isinstance(start, Mapping):
        kept["start_posture"] = {key: value for key, value in start.items() if key != "name"}
    if isinstance(setup, Mapping) and setup.get("posture") in (None, named):
        kept["round"] = {key: value for key, value in setup.items() if key != "posture"}
    return kept


def without_removed_round_keys(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("round"), Mapping):
        return doc
    setup = doc["round"]
    kept = {key: value for key, value in setup.items() if key in (*ROUND_FIELDS, "posture")}
    if kept.keys() == setup.keys() or not isinstance(doc.get("problem"), Mapping):
        return {**doc, "round": kept}
    side, missions = seat_before_matchups_removed(doc["problem"].get("side"), setup.get("matchups"), setup.get("missions"))
    if "missions" in setup:
        kept["missions"] = missions
    return {**doc, "problem": {**doc["problem"], "side": side}, "round": kept}


def written(found: Problem, doc: Mapping) -> None:
    given = {**PROBLEM_DEFAULTS, **doc["problem"]}
    found.side, found.title = given["side"], given["title"]
    found.summary, found.body, found.published = given["summary"], given["body"], given["published"]
    found.wargame_id = given["wargame"]
    start = doc.get("start_posture")
    found.start_posture = None if start is None else {
        "suricata_rules": start.get("suricata_rules", ""), "waf_files": dict(start.get("waf_files", {}))}
    found.save()
    setup = doc["round"]
    RoundSetup.objects.update_or_create(problem=found, defaults={
        "time_limit_s": setup.get("time_limit_s"),
        "bot_steps": setup.get("bot_steps", []),
        "missions": setup.get("missions"),
    })


def delete_problem(problem_id: int) -> None:
    found = problem(problem_id)
    try:
        with transaction.atomic():
            found.delete()
    except ProtectedError as refused:
        raise errors.Conflict(code="in_use") from refused


def wargame_part(declared: catalog.Wargame) -> dict[str, Any]:
    return {"id": declared.id, "name": declared.name, "version": declared.version, "image": declared.target_image,
            "port": declared.port, "public_url": declared.public_url, "hosts": list(declared.hosts),
            "judge_files": list(declared.judge_files)}


def objectives_part(declared: catalog.Wargame) -> list[dict[str, Any]]:
    return [{"key": tier.key, "name": tier.name, "rule": tier.rule} for tier in declared.objectives]


def missions_part(declared: catalog.Wargame, setup: RoundSetup | None) -> list[dict[str, Any]]:
    if setup is not None and setup.missions is not None:
        return list(setup.missions)
    return [dict(step) for step in declared.missions]


def declared_round_part(declared: catalog.Wargame) -> dict[str, Any]:
    return {"benign_cases": list(declared.benign_cases), "limit_floor_rpm": declared.limit_floor_rpm,
            "limit_floor_burst": declared.limit_floor_burst}


def snapshot(found: Problem) -> dict[str, Any]:
    declared = read_wargame(found.wargame_id)
    setup = setup_of(found)
    frozen = {
        "problem": {"id": found.pk, "side": found.side, "title": found.title,
                    "summary": found.summary, "body": found.body, "revision": found.revision},
        "wargame": wargame_part(declared),
        "start_posture": found.start_posture,
        "objectives": objectives_part(declared),
        "cases": declared.round_cases,
        "missions": missions_part(declared, setup),
        "round": None,
    }
    if setup is not None:
        frozen["round"] = {
            **setup_document(setup),
            "matchups": matchups_of(found),
            **declared_round_part(declared),
        }
    return json.loads(json.dumps(frozen))


def wargame_snapshot(wargame_id: str) -> dict[str, Any]:
    declared = read_wargame(wargame_id)
    frozen = {
        "problem": None,
        "wargame": wargame_part(declared),
        "start_posture": None,
        "objectives": objectives_part(declared),
        "cases": declared.round_cases,
        "missions": missions_part(declared, None),
        "round": {"matchups": [matchup.value for matchup in WARGAME_MATCHUPS],
                  "time_limit_s": settings.PVP_TIME_LIMIT_SECONDS, "bot_steps": [],
                  **declared_round_part(declared)},
    }
    return json.loads(json.dumps(frozen))


def round_snapshot(found: Problem | None, wargame_id: str) -> dict[str, Any]:
    return snapshot(found) if found is not None else wargame_snapshot(wargame_id)
