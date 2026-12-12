from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F, ProtectedError

from cr import errors
from domain.problems import (POSTURE_NAME_MAX, ROUND_FIELDS, matchups_for, seat_before_matchups_removed,
                             validate_problem)
from domain.round_rules import WARGAME_MATCHUPS
from sandbox.crs import editable, refusals
from training.content import bot_catalog, catalog
from training.content import wargames as stored_wargames
from training.models import Posture, Problem, RoundSetup

DOCUMENT_KEYS = ("problem", "round", "start_posture")
PROBLEM_DEFAULTS = {"summary": "", "body": "", "published": False}
POSTURE_KEYS = ("name", "suricata_rules", "waf_files")
INLINE_POSTURE_KEYS = (*POSTURE_KEYS, "revision")


def read_catalog() -> dict[str, catalog.Wargame]:
    return {wargame.id: wargame for wargame in stored_wargames.usable()}


def read_wargame(wargame_id: str) -> catalog.Wargame:
    return stored_wargames.read(wargame_id)


def customer_traffic() -> dict[str, Any]:
    return catalog.customer_traffic()


def wargames() -> list[catalog.Wargame]:
    return stored_wargames.usable()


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


def problem(problem_id: int) -> Problem:
    found = Problem.objects.filter(pk=problem_id).first()
    if found is None:
        raise errors.NotFound(code="unknown_problem")
    return found


def posture_document(posture: Posture | None) -> dict | None:
    if posture is None:
        return None
    return {"name": posture.name, "suricata_rules": posture.suricata_rules, "waf_files": posture.waf_files}


def setup_document(setup: RoundSetup | None) -> dict | None:
    if setup is None:
        return None
    return {"posture": setup.posture.name if setup.posture else None, "time_limit_s": setup.time_limit_s,
            "bot_steps": setup.bot_steps, "missions": setup.missions}


def matchups_of(found: Problem) -> list[str]:
    return list(matchups_for(found.side))


def setup_of(found: Problem) -> RoundSetup | None:
    return RoundSetup.objects.filter(problem=found).select_related("posture").first()


def exported(found: Problem) -> dict:
    return {
        "problem": {"wargame": found.wargame_id, "side": found.side, "title": found.title,
                    "summary": found.summary, "body": found.body, "published": found.published},
        "round": setup_document(setup_of(found)),
        "start_posture": posture_document(found.start_posture),
    }


def document(found: Problem) -> dict:
    shown = exported(found)
    shown["problem"] = {"id": found.pk, **shown["problem"], "revision": found.revision,
                        "author": found.author.username if found.author else (found.author_name or None),
                        "updated": found.updated}
    if found.start_posture is not None:
        shown["start_posture"]["revision"] = found.start_posture.revision
    return shown


def export(problem_id: int) -> dict:
    return exported(problem(problem_id))


def shown_errors(found) -> tuple[errors.FieldError, ...]:
    return tuple(errors.FieldError(path=error.path, code=error.code,
                                   params={name: list(value) if isinstance(value, tuple) else value
                                           for name, value in error.params}) for error in found)


def validate(doc: object) -> list[errors.FieldError]:
    if not isinstance(doc, Mapping):
        return [errors.FieldError(path="", code="not_an_object")]
    declared = read_catalog()
    found = list(shown_errors(validate_problem(doc, {
        key: replace(value.for_validation(), steps=bot_catalog.step_ids())
        for key, value in declared.items()}, stored_wargames.unchecked_ids())))
    found += [errors.FieldError(path=key, code="unknown_field", params={"choices": list(DOCUMENT_KEYS)})
              for key in doc if key not in DOCUMENT_KEYS]
    problem_part = doc.get("problem")
    wargame = declared.get(problem_part.get("wargame")) if isinstance(problem_part, Mapping) else None
    found += start_posture_errors(doc.get("start_posture"))
    found += setup_errors(doc.get("round"), doc.get("start_posture"), wargame)
    return found


def start_posture_errors(given: object) -> list[errors.FieldError]:
    if given is None:
        return []
    if not isinstance(given, Mapping):
        return [errors.FieldError(path="start_posture", code="not_an_object")]
    found = [errors.FieldError(path=f"start_posture.{key}", code="unknown_field",
                               params={"choices": list(INLINE_POSTURE_KEYS)})
             for key in given if key not in INLINE_POSTURE_KEYS]
    revision = given.get("revision")
    if "revision" in given and (type(revision) is not int or revision < 1):
        found.append(errors.FieldError(path="start_posture.revision", code="not_a_positive_integer"))
    return found + posture_errors(given, "start_posture.")


def posture_errors(given: Mapping, at: str) -> list[errors.FieldError]:
    found = []
    if not isinstance(given.get("name"), str) or not given["name"].strip():
        found.append(errors.FieldError(path=f"{at}name", code="required"))
    elif len(given["name"]) > POSTURE_NAME_MAX:
        found.append(errors.FieldError(path=f"{at}name", code="max_length", params={"max": POSTURE_NAME_MAX}))
    if not isinstance(given.get("suricata_rules", ""), str):
        found.append(errors.FieldError(path=f"{at}suricata_rules", code="not_a_text"))
    found += [errors.FieldError(path=f"{at}waf_files" + (f".{one['file']}" if one["file"] else ""), code="crs_refused",
                                line=one["line"], params={"message": one["message"]})
              for one in refusals(given.get("waf_files", {}))]
    return found


def setup_errors(setup: object, start: object, wargame: catalog.Wargame | None) -> list[errors.FieldError]:
    if not isinstance(setup, Mapping) or wargame is None:
        return []
    found = []
    named = setup.get("posture")
    inline = start.get("name") if isinstance(start, Mapping) else None
    stored = sorted(Posture.objects.filter(wargame_id=wargame.id).values_list("name", flat=True))
    if named is not None and named != inline and named not in stored:
        offered = sorted({*stored, inline}) if isinstance(inline, str) and inline.strip() else stored
        found.append(errors.FieldError(path="round.posture", code="unknown_posture", params={"choices": offered}))
    return found


def validated(doc: object) -> None:
    found = validate(doc)
    if found:
        raise errors.Invalid(errors=tuple(found))


def save_document(doc: Mapping, base_revision: object = None, *, problem_id: int | None = None, author=None,
                  by_name: bool = False) -> Problem:
    doc = {key: value for key, value in doc.items() if key != "base_revision"} if isinstance(doc, Mapping) else doc
    expected = stored_wargames.revision_given(base_revision) if problem_id is not None else None
    validated(doc)
    with transaction.atomic():
        stored_wargames.held_until_commit(doc["problem"]["wargame"], "problem.wargame")
        if problem_id is None:
            found = Problem(author=author, author_name=author.username if author else "")
        else:
            moved = Problem.objects.filter(pk=problem_id, revision=expected).update(revision=F("revision") + 1)
            found = Problem.objects.filter(pk=problem_id).first()
            if found is None:
                raise errors.NotFound(code="unknown_problem")
            if not moved:
                raise errors.Conflict(code="stale_revision", params={"current_revision": found.revision})
        written(found, doc, by_name)
    return found


def import_document(doc: Mapping, author=None) -> Problem:
    return save_document(unpublished(without_removed_round_keys(without_kind(doc))), author=author, by_name=True)


def unpublished(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("problem"), Mapping):
        return doc
    return {**doc, "problem": {**doc["problem"], "published": False}}


def without_kind(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("problem"), Mapping):
        return doc
    return {**doc, "problem": {key: value for key, value in doc["problem"].items() if key != "kind"}}


def without_removed_round_keys(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("round"), Mapping):
        return doc
    setup = doc["round"]
    kept = {key: value for key, value in setup.items() if key in ROUND_FIELDS}
    if kept.keys() == setup.keys() or not isinstance(doc.get("problem"), Mapping):
        return {**doc, "round": kept}
    side, missions = seat_before_matchups_removed(doc["problem"].get("side"), setup.get("matchups"), setup.get("missions"))
    if "missions" in setup:
        kept["missions"] = missions
    return {**doc, "problem": {**doc["problem"], "side": side}, "round": kept}


def written(found: Problem, doc: Mapping, by_name: bool = False) -> None:
    given = {**PROBLEM_DEFAULTS, **doc["problem"]}
    found.side, found.title = given["side"], given["title"]
    found.summary, found.body, found.published = given["summary"], given["body"], given["published"]
    found.wargame_id = given["wargame"]
    start = doc.get("start_posture")
    read_at = None if by_name or not isinstance(start, Mapping) else start.get("revision")
    found.start_posture = kept_posture(given["wargame"], start, read_at)
    found.save()
    setup = doc.get("round")
    if setup is None:
        RoundSetup.objects.filter(problem=found).delete()
        return
    named = setup.get("posture")
    RoundSetup.objects.update_or_create(problem=found, defaults={
        "posture": Posture.objects.get(wargame_id=found.wargame_id, name=named) if named else None,
        "time_limit_s": setup.get("time_limit_s"),
        "bot_steps": setup.get("bot_steps", []),
        "missions": setup.get("missions"),
    })


def kept_posture(wargame_id: str, given: Mapping | None, read_at: int | None = None) -> Posture | None:
    if given is None:
        return None
    contents = {"suricata_rules": given.get("suricata_rules", ""), "waf_files": dict(given.get("waf_files") or {})}
    kept = Posture.objects.select_for_update().filter(wargame_id=wargame_id, name=given["name"]).first()
    if kept is None:
        if read_at is not None:
            raise errors.Conflict(code="stale_revision", path="start_posture")
        return Posture.objects.create(wargame_id=wargame_id, name=given["name"], **contents)
    if read_at is not None and kept.revision != read_at:
        raise errors.Conflict(code="stale_revision", path="start_posture", params={"current_revision": kept.revision})
    if {"suricata_rules": kept.suricata_rules, "waf_files": kept.waf_files} != contents:
        Posture.objects.filter(pk=kept.pk).update(**contents, revision=F("revision") + 1)
        kept.refresh_from_db()
    return kept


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
        "start_posture": posture_document(found.start_posture),
        "objectives": objectives_part(declared),
        "cases": declared.round_cases,
        "missions": missions_part(declared, setup),
        "round": None,
    }
    if setup is not None:
        frozen["round"] = {
            **setup_document(setup),
            "matchups": matchups_of(found),
            "posture": posture_document(setup.posture or found.start_posture),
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
        "round": {"matchups": [matchup.value for matchup in WARGAME_MATCHUPS], "posture": None,
                  "time_limit_s": settings.PVP_TIME_LIMIT_SECONDS, "bot_steps": [],
                  **declared_round_part(declared)},
    }
    return json.loads(json.dumps(frozen))


def round_snapshot(found: Problem | None, wargame_id: str) -> dict[str, Any]:
    return snapshot(found) if found is not None else wargame_snapshot(wargame_id)


def postures():
    return Posture.objects.all()


def posture(posture_id: int) -> Posture:
    found = Posture.objects.filter(pk=posture_id).first()
    if found is None:
        raise errors.NotFound(code="unknown_posture")
    return found


def save_posture(given: object, posture_id: int | None = None) -> Posture:
    if not isinstance(given, Mapping):
        raise errors.Invalid(code="not_an_object")
    expected = stored_wargames.revision_given(given.get("base_revision")) if posture_id is not None else None
    found = [errors.FieldError(path=key, code="unknown_field") for key in given
             if key not in (*POSTURE_KEYS, "wargame", "base_revision")]
    if not stored_wargames.stored().filter(pk=str(given.get("wargame"))).exists():
        found.append(errors.FieldError(path="wargame", code="unknown_wargame"))
    found += posture_errors(given, "")
    if not found and Posture.objects.filter(wargame_id=given["wargame"], name=given["name"]).exclude(
            pk=posture_id).exists():
        found.append(errors.FieldError(path="name", code="name_taken"))
    if found:
        raise errors.Invalid(errors=tuple(found))
    kept = Posture() if posture_id is None else posture(posture_id)
    if posture_id is not None and kept.wargame_id != given["wargame"]:
        raise errors.Invalid(errors=(errors.FieldError(path="wargame", code="invalid"),))
    with transaction.atomic():
        if posture_id is not None:
            if not Posture.objects.filter(pk=posture_id, revision=expected).update(revision=F("revision") + 1):
                raise errors.Conflict(code="stale_revision", params={"current_revision": posture(posture_id).revision})
            kept.refresh_from_db(fields=["revision"])
        kept.wargame_id, kept.name = given["wargame"], given["name"]
        kept.suricata_rules, kept.waf_files = given.get("suricata_rules", ""), dict(given.get("waf_files") or {})
        kept.save()
    return kept
