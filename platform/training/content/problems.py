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
from domain.problems import validate_problem
from domain.round_rules import WARGAME_MATCHUPS
from sandbox.crs import editable, refusals
from training.content import bot_catalog, catalog
from training.models import Posture, Problem, RoundSetup, Wargame

DOCUMENT_KEYS = ("problem", "round", "start_posture")
PROBLEM_DEFAULTS = {"summary": "", "body": "", "published": False}
DEFAULT_BENIGN_EVERY_S = 60
POSTURE_KEYS = ("name", "suricata_rules", "waf_files")


def source() -> Path:
    return Path(settings.CR_SOURCE)


def read_catalog() -> dict[str, catalog.Wargame]:
    return {wargame.id: wargame for wargame in catalog.wargames(source())}


def has_customers(wargame_id: str) -> bool:
    return catalog.has_customers(source(), wargame_id)


def sync_wargames() -> dict[str, catalog.Wargame]:
    declared = read_catalog()
    for wargame in declared.values():
        Wargame.objects.update_or_create(id=wargame.id, defaults={
            "title": wargame.title, "image": wargame.image, "public_url": wargame.public_url,
            "hosts": list(wargame.hosts), "objective_model": wargame.objective_model,
            "case_file": wargame.case_file, "default_traffic": wargame.default_traffic,
        })
    return declared


def wargames() -> list[catalog.Wargame]:
    return list(sync_wargames().values())


def case_titles(wargame_id: str) -> dict[str, str]:
    return {case.name: case.title or case.name for case in catalog.read(source(), wargame_id).cases}


def wargame_objectives(wargame_id: str) -> list[dict[str, str]]:
    return [{"key": tier.key, "name": tier.name} for tier in catalog.read(source(), wargame_id).objectives]


def titled(rows, titles: Mapping[str, str]) -> list[dict]:
    return [{**row, "title": titles.get(row["case"], row["case"])} for row in rows]


def with_expect(rows, expects: Mapping[str, str | None]) -> list[dict]:
    return [{**row, "expect": expects.get(row["case"])} for row in rows]


def probe_case_choices(wargame_id: str) -> list[dict[str, str]]:
    read = catalog.read(source(), wargame_id)
    return [{"name": case.name, "title": case.title or case.name} for case in read.cases
            if case.malicious and case.name in read.recorded]


def probes_of(wargame_id: str) -> dict | None:
    read = catalog.read(source(), wargame_id)
    if read.probes is None:
        return None
    return {"recorded_at": read.probes.recorded_at, "recorded": len(read.recorded), "total": len(read.cases)}


def secret_rotates(wargame_id: str) -> bool:
    return catalog.read(source(), wargame_id).secret_rotates


def objective_names(wargame_id: str) -> list[dict[str, Any]]:
    return [{"key": tier.key, "name": tier.name, "difficulty": tier.difficulty}
            for tier in catalog.read(source(), wargame_id).objectives]


def cases_of(wargame_id: str) -> list[dict[str, Any]]:
    read = catalog.read(source(), wargame_id)
    return [{"name": case.name, "title": case.title or case.name, "malicious": case.malicious,
             "tool_case": case.tool_case, "recorded": case.name in read.recorded, "expect": case.expect}
            for case in read.cases]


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
    return {"matchups": setup.matchups, "posture": setup.posture.name if setup.posture else None,
            "probe_cases": setup.probe_cases, "objectives": setup.objectives,
            "traffic": setup.traffic, "benign_every_s": setup.benign_every_s, "time_limit_s": setup.time_limit_s,
            "bot_steps": setup.bot_steps, "missions": setup.missions}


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
    declared = sync_wargames()
    found = list(shown_errors(validate_problem(doc, {
        key: replace(value.for_validation(), steps=bot_catalog.step_ids())
        for key, value in declared.items()})))
    found += [errors.FieldError(path=key, code="unknown_field", params={"choices": list(DOCUMENT_KEYS)})
              for key in doc if key not in DOCUMENT_KEYS]
    problem_part = doc.get("problem")
    wargame = declared.get(problem_part.get("wargame")) if isinstance(problem_part, Mapping) else None
    found += start_posture_errors(doc.get("start_posture"))
    found += setup_errors(doc.get("round"), doc.get("start_posture"), wargame)
    return found


def publishing_errors(doc: object) -> list[errors.FieldError]:
    if isinstance(doc, Mapping) and isinstance(doc.get("problem"), Mapping):
        doc = {**doc, "problem": {**doc["problem"], "published": True}}
    return validate(doc)


def start_posture_errors(given: object) -> list[errors.FieldError]:
    if given is None:
        return []
    if not isinstance(given, Mapping):
        return [errors.FieldError(path="start_posture", code="not_an_object")]
    return [errors.FieldError(path=f"start_posture.{key}", code="unknown_field", params={"choices": list(POSTURE_KEYS)})
            for key in given if key not in POSTURE_KEYS] + posture_errors(given, "start_posture.")


def posture_errors(given: Mapping, at: str) -> list[errors.FieldError]:
    found = []
    if not isinstance(given.get("name"), str) or not given["name"].strip():
        found.append(errors.FieldError(path=f"{at}name", code="required"))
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
    traffic = setup.get("traffic")
    if traffic is not None and traffic not in wargame.traffic_profiles:
        found.append(errors.FieldError(path="round.traffic", code="unknown_profile",
                                       params={"choices": sorted(wargame.traffic_profiles)}))
    return found


def validated(doc: object) -> None:
    found = validate(doc)
    if found:
        raise errors.Invalid(errors=tuple(found))


def revision_given(base_revision: object) -> int:
    if type(base_revision) is not int:
        raise errors.Invalid(code="required", path="base_revision")
    return base_revision


def save_document(doc: Mapping, base_revision: object = None, *, problem_id: int | None = None, author=None) -> Problem:
    doc = {key: value for key, value in doc.items() if key != "base_revision"} if isinstance(doc, Mapping) else doc
    expected = revision_given(base_revision) if problem_id is not None else None
    validated(doc)
    with transaction.atomic():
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
    return save_document(unpublished(without_cards(without_kind(doc))), author=author)


def unpublished(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("problem"), Mapping):
        return doc
    return {**doc, "problem": {**doc["problem"], "published": False}}


def without_kind(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("problem"), Mapping):
        return doc
    return {**doc, "problem": {key: value for key, value in doc["problem"].items() if key != "kind"}}


def without_cards(doc: Mapping) -> Mapping:
    if not isinstance(doc, Mapping) or not isinstance(doc.get("round"), Mapping):
        return doc
    return {**doc, "round": {key: value for key, value in doc["round"].items() if key != "cards"}}


def written(found: Problem, doc: Mapping) -> None:
    given = {**PROBLEM_DEFAULTS, **doc["problem"]}
    found.side, found.title = given["side"], given["title"]
    found.summary, found.body, found.published = given["summary"], given["body"], given["published"]
    found.wargame_id = given["wargame"]
    found.start_posture = kept_posture(given["wargame"], doc.get("start_posture"))
    found.save()
    setup = doc.get("round")
    if setup is None:
        RoundSetup.objects.filter(problem=found).delete()
        return
    named = setup.get("posture")
    RoundSetup.objects.update_or_create(problem=found, defaults={
        "matchups": setup["matchups"],
        "posture": Posture.objects.get(wargame_id=found.wargame_id, name=named) if named else None,
        "probe_cases": setup.get("probe_cases", []), "objectives": setup.get("objectives", []),
        "traffic": setup.get("traffic"),
        "benign_every_s": setup.get("benign_every_s", DEFAULT_BENIGN_EVERY_S),
        "time_limit_s": setup.get("time_limit_s"),
        "bot_steps": setup.get("bot_steps", []),
        "missions": setup.get("missions"),
    })


def kept_posture(wargame_id: str, given: Mapping | None) -> Posture | None:
    if given is None:
        return None
    kept, _ = Posture.objects.update_or_create(wargame_id=wargame_id, name=given["name"], defaults={
        "suricata_rules": given.get("suricata_rules", ""), "waf_files": dict(given.get("waf_files") or {})})
    return kept


def delete_problem(problem_id: int) -> None:
    found = problem(problem_id)
    try:
        with transaction.atomic():
            found.delete()
    except ProtectedError as refused:
        raise errors.Conflict(code="in_use") from refused


def wargame_part(declared: catalog.Wargame) -> dict[str, Any]:
    return {"id": declared.id, "app": declared.app, "title": declared.title, "image": declared.image,
            "public_url": declared.public_url, "hosts": list(declared.hosts),
            "objective_model": declared.objective_model, "case_file": declared.case_file,
            "secret": declared.secret}


def objectives_part(declared: catalog.Wargame, chosen: set[str] | None) -> list[dict[str, Any]]:
    return [{"key": tier.key, "name": tier.name, "difficulty": tier.difficulty,
             "rule": tier.rule}
            for tier in declared.objectives if chosen is None or tier.key in chosen]


def missions_part(declared: catalog.Wargame, setup: RoundSetup | None) -> list[dict[str, Any]]:
    if setup is not None and setup.missions is not None:
        return list(setup.missions)
    return [dict(step) for step in declared.missions]


def default_missions(wargame_id: str) -> list[dict[str, Any]]:
    return [dict(step) for step in catalog.read(source(), wargame_id).missions]


def declared_round_part(declared: catalog.Wargame) -> dict[str, Any]:
    return {"benign_cases": list(declared.benign_cases), "limit_floor_rpm": declared.limit_floor_rpm,
            "limit_floor_burst": declared.limit_floor_burst}


def snapshot(found: Problem) -> dict[str, Any]:
    declared = catalog.read(source(), found.wargame_id)
    setup = setup_of(found)
    chosen = set(setup.objectives) if setup and setup.objectives else None
    frozen = {
        "problem": {"id": found.pk, "side": found.side, "title": found.title,
                    "summary": found.summary, "body": found.body, "revision": found.revision},
        "wargame": wargame_part(declared),
        "start_posture": posture_document(found.start_posture),
        "objectives": objectives_part(declared, chosen),
        "missions": missions_part(declared, setup),
        "round": None,
    }
    if setup is not None:
        frozen["round"] = {
            **setup_document(setup),
            "posture": posture_document(setup.posture or found.start_posture),
            "traffic": setup.traffic or declared.default_traffic,
            **declared_round_part(declared),
        }
    return json.loads(json.dumps(frozen))


def wargame_snapshot(wargame_id: str) -> dict[str, Any]:
    declared = catalog.read(source(), wargame_id)
    frozen = {
        "problem": None,
        "wargame": wargame_part(declared),
        "start_posture": None,
        "objectives": objectives_part(declared, None),
        "missions": missions_part(declared, None),
        "round": {"matchups": [matchup.value for matchup in WARGAME_MATCHUPS], "posture": None, "probe_cases": [], "objectives": [],
                  "traffic": declared.default_traffic, "benign_every_s": DEFAULT_BENIGN_EVERY_S,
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
    declared = sync_wargames()
    found = [errors.FieldError(path=key, code="unknown_field") for key in given
             if key not in (*POSTURE_KEYS, "wargame")]
    if given.get("wargame") not in declared:
        found.append(errors.FieldError(path="wargame", code="unknown_wargame"))
    found += posture_errors(given, "")
    if not found and Posture.objects.filter(wargame_id=given["wargame"], name=given["name"]).exclude(
            pk=posture_id).exists():
        found.append(errors.FieldError(path="name", code="name_taken"))
    if found:
        raise errors.Invalid(errors=tuple(found))
    kept = Posture() if posture_id is None else posture(posture_id)
    kept.wargame_id, kept.name = given["wargame"], given["name"]
    kept.suricata_rules, kept.waf_files = given.get("suricata_rules", ""), dict(given.get("waf_files") or {})
    kept.save()
    return kept
