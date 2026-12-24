from __future__ import annotations

import json
import shutil
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, ProtectedError
from django.utils import timezone

from cr import errors
from cr.config import SITE_PORTS, WARGAME_ID, in_number_order, numbered, site_name
from domain.wargames import export_errors
from training.content import catalog
from training.models import Allocation, Problem, Round, RoundRecord, Wargame, WargameVersion

UNCHECKED, RUNNING, PASSED, FAILED = "unchecked", "running", "passed", "failed"
MADE_BY_THE_CHECK = ("image", "benign_requests")
CHECK = "check"
BUILT_FROM_A_VERSION = (CHECK, "try")
RECHECK_SECONDS = 5.0
_built: dict[tuple[str, int], tuple[float, catalog.Wargame]] = {}
_building = threading.Lock()


MANIFEST = "manifest.json"
PASSED_KEPT = 2


def probes_of_wargame(wargame_id: str) -> Path:
    return Path(settings.CR_PROBES) / wargame_id


def probes_folder(wargame_id: str, number: int) -> Path:
    return probes_of_wargame(wargame_id) / f"v{number}"


def probes_cleared(wargame_id: str) -> None:
    shutil.rmtree(probes_of_wargame(wargame_id), ignore_errors=True)


def passed_kept(wargame_id: str):
    return WargameVersion.objects.filter(wargame=wargame_id, check_state=PASSED).order_by("-number")[:PASSED_KEPT]


def probes_trimmed(checked: int) -> None:
    version = WargameVersion.objects.get(pk=checked)
    passed = [one.number for one in passed_kept(version.wargame_id)]
    unjudged = (Round.objects.filter(judged_at=None, snapshot__wargame__id=version.wargame_id)
                .values_list("snapshot__wargame__version", flat=True))
    kept = {probes_folder(version.wargame_id, int(number or 0)) for number in (version.number, *passed, *unjudged)}
    for folder in probes_of_wargame(version.wargame_id).glob("*"):
        if folder not in kept:
            shutil.rmtree(folder, ignore_errors=True)


def recorded_cases(folder: Path) -> dict[str, Any]:
    try:
        declared = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    cases = declared.get("cases") if isinstance(declared, dict) else None
    return dict(cases) if isinstance(cases, dict) else {}


def stored():
    return Wargame.objects.filter(deleted=None)


def stored_wargame(wargame_id: str) -> Wargame:
    found = stored().filter(pk=wargame_id).first()
    if found is None:
        raise errors.NotFound(code="not_found", path="wargame")
    return found


def latest(found: Wargame) -> WargameVersion | None:
    return found.versions.order_by("-number").first()


def latest_passed(found: Wargame) -> WargameVersion | None:
    return found.versions.filter(check_state=PASSED).order_by("-number").first()


def built(found: Wargame, version: WargameVersion) -> catalog.Wargame:
    key = (found.pk, version.pk)
    now = time.monotonic()
    with _building:
        held = _built.get(key)
    if held is not None and now - held[0] < RECHECK_SECONDS and (held[1].name, held[1].lead, held[1].about) == (
            found.name, found.lead, found.about):
        return held[1]
    made = catalog.built(found.pk, version.number, version.document, name=found.name, lead=found.lead,
                         about=found.about)
    with _building:
        _built[key] = (now, made)
    return made


def passed_versions() -> list[tuple[Wargame, WargameVersion]]:
    held = {}
    for version in (WargameVersion.objects.filter(check_state=PASSED, wargame__deleted=None)
                    .select_related("wargame").order_by("wargame_id", "number")):
        held[version.wargame_id] = (version.wargame, version)
    return [held[wargame_id] for wargame_id in in_number_order(held)]


def ready_counts() -> dict[str, int]:
    counts = dict(stored().filter(ready_ranges__gt=0, versions__check_state=PASSED).distinct()
                  .values_list("pk", "ready_ranges"))
    return {wargame_id: counts[wargame_id] for wargame_id in in_number_order(counts)}


def first_to_pass(version_id: int) -> str:
    version = WargameVersion.objects.filter(pk=version_id).first()
    if version is None or WargameVersion.objects.filter(wargame_id=version.wargame_id, check_state=PASSED).exists():
        return ""
    return version.wargame_id


def kept_ready(leaving: str = "") -> int:
    return sum(count for wargame_id, count in ready_counts().items() if wargame_id != leaving)


def usable() -> list[catalog.Wargame]:
    return [built(found, version) for found, version in passed_versions()]


def usable_ids() -> set[str]:
    return {found.pk for found, _ in passed_versions()}


def unchecked_ids() -> frozenset[str]:
    return frozenset(stored().exclude(pk__in=usable_ids()).values_list("pk", flat=True))


def refusal(wargame_id: str, path: str) -> errors.Invalid:
    known = isinstance(wargame_id, str) and stored().filter(pk=wargame_id).exists()
    return errors.Invalid(code="wargame_not_checked" if known else "unknown_wargame", path=path)


def read(wargame_id: str) -> catalog.Wargame:
    found = stored().filter(pk=wargame_id).first()
    version = latest_passed(found) if found is not None else None
    if version is None:
        raise refusal(wargame_id, "wargame")
    return built(found, version)


def checked_documents() -> dict[str, Mapping[str, Any]]:
    found = {}
    for held in Allocation.objects.filter(purpose__in=BUILT_FROM_A_VERSION, closed=None).exclude(checked_version=None):
        version = WargameVersion.objects.filter(wargame_id=held.wargame_id, number=held.checked_version).first()
        if version is not None:
            found[held.range_wargame] = version.document
    return found


_targets_held: list = []


def forget() -> None:
    with _building:
        _targets_held.clear()
        _built.clear()


def targets() -> dict[str, Mapping[str, Any]]:
    now = time.monotonic()
    with _building:
        held = list(_targets_held)
    if held and now - held[0] < RECHECK_SECONDS:
        return {**held[1], **checked_documents()}
    found = {wargame.pk: version.document for wargame, version in passed_versions()}
    with _building:
        _targets_held[:] = [now, found]
    return {**found, **checked_documents()}


def shown_errors(found) -> tuple[errors.FieldError, ...]:
    return tuple(errors.FieldError(path=error.path, code=error.code, line=dict(error.params).get("line"),
                                   params={name: list(value) if isinstance(value, tuple) else value
                                           for name, value in error.params if name != "line"}) for error in found)


def checked(doc: object) -> Mapping[str, Any]:
    found = shown_errors(export_errors(doc, SITE_PORTS))
    if found:
        raise errors.Invalid(errors=found)
    return doc


def wargame_part(found: Wargame) -> dict[str, str]:
    return {"name": found.name, "lead": found.lead, "about": found.about}


def exported(found: Wargame) -> dict[str, Any]:
    version = latest(found)
    if version is None:
        raise errors.NotFound(code="not_found", path="wargame")
    left_out = ("image",) if "docker" in version.document else ()
    return {"wargame": wargame_part(found),
            "document": {key: value for key, value in version.document.items() if key not in left_out}}


def export(wargame_id: str) -> dict[str, Any]:
    return exported(stored_wargame(wargame_id))


def checks_running(wargame_id: str):
    return WargameVersion.objects.filter(wargame_id=wargame_id, check_result__state=RUNNING)


def bakes_running(wargame_id: str):
    return checks_running(wargame_id).filter(check_result__allocation=None)


def being_checked(wargame_id: str, own: int | None = None) -> bool:
    return (Allocation.objects.filter(purpose=CHECK, wargame_id=wargame_id, closed=None).exists()
            or bakes_running(wargame_id).exclude(pk=own).exists())


def baked_or_booted(wargame_id: str) -> bool:
    return (bakes_running(wargame_id).exists()
            or Allocation.objects.filter(wargame_id=wargame_id, closed=None).exists())


def problems_deleted(found: Wargame) -> None:
    try:
        Problem.objects.filter(wargame=found).delete()
    except ProtectedError as played:
        raise errors.Conflict(code="in_use") from played


def ever_used(found: Wargame) -> bool:
    return (RoundRecord.objects.filter(wargame=found).exists()
            or Allocation.objects.filter(wargame=found).exclude(purpose__in=BUILT_FROM_A_VERSION).exists())


def removed(found: Wargame) -> None:
    Allocation.objects.filter(wargame=found, purpose__in=BUILT_FROM_A_VERSION).delete()
    found.delete()


def next_id() -> str:
    taken = {numbered(wargame_id)[0] for wargame_id in Wargame.objects.values_list("pk", flat=True)
             if WARGAME_ID.fullmatch(wargame_id)}
    made = f"w{min(set(range(1, len(taken) + 2)) - taken)}"
    if not WARGAME_ID.fullmatch(made):
        raise errors.Conflict(code="conflict", path="wargame")
    return made


def named(found: Wargame, given: Mapping[str, Any]) -> None:
    found.name = given["name"].strip()
    found.lead = (given.get("lead") or "").strip()
    found.about = given.get("about") or ""


def versioned(found: Wargame, document: Mapping[str, Any], author, state: str = UNCHECKED,
              result: Mapping | None = None) -> WargameVersion:
    held = latest(found)
    return WargameVersion.objects.create(
        wargame=found, number=(held.number if held else 0) + 1, document=dict(document),
        author=author if getattr(author, "pk", None) else None,
        author_name=getattr(author, "username", "") or "", check_state=state, check_result=result)


def docker_of(document: Mapping[str, Any]) -> str | None:
    return document.get("docker")


def carried_over(given: Mapping[str, Any], held: Mapping[str, Any] | None) -> dict[str, Any]:
    if "docker" not in given:
        return dict(given)
    kept = {key: value for key, value in given.items() if key != "image"}
    if held is None:
        return kept
    if held.get("docker") != given["docker"]:
        return {key: value for key, value in kept.items() if key not in MADE_BY_THE_CHECK}
    return {**{key: held[key] for key in MADE_BY_THE_CHECK if key in held}, **kept}


def filled_in(version_id: int, **found: Any) -> WargameVersion:
    with transaction.atomic():
        Wargame.objects.filter(versions=version_id).update(revision=F("revision") + 1)
        version = WargameVersion.objects.select_for_update().get(pk=version_id)
        version.document = {key: value for key, value in {**version.document, **found}.items() if value is not None}
        version.save(update_fields=["document"])
    forget()
    return version


def site_images_kept(wargame_id: str) -> set[str]:
    found = stored().filter(pk=wargame_id).first()
    own = [version.document.get("image") for version in (latest(found), *passed_kept(wargame_id)) if version] if found else []
    others = WargameVersion.objects.exclude(wargame_id=wargame_id).values_list("document__image", flat=True)
    return {str(image) for image in (*own, *others) if image}


def created(doc: Mapping[str, Any], author, state: str = UNCHECKED, result: Mapping | None = None) -> Wargame:
    for _ in range(3):
        try:
            with transaction.atomic():
                found = Wargame(pk=next_id())
                named(found, doc["wargame"])
                found.save(force_insert=True)
                versioned(found, carried_over(doc["document"], None), author, state, result)
        except IntegrityError:
            continue
        probes_cleared(found.pk)
        return found
    raise errors.Conflict(code="conflict", path="wargame")


def create(doc: object, author=None) -> Wargame:
    return created(checked(doc), author)


def revision_given(base_revision: object) -> int:
    if type(base_revision) is not int:
        raise errors.Invalid(code="required", path="base_revision")
    return base_revision


def update(wargame_id: str, doc: object, base_revision: object, author=None) -> Wargame:
    given = {key: value for key, value in doc.items() if key != "base_revision"} if isinstance(doc, Mapping) else doc
    expected = revision_given(base_revision)
    given = checked(given)
    with transaction.atomic():
        moved = stored().filter(pk=wargame_id, revision=expected).update(revision=F("revision") + 1)
        found = stored().filter(pk=wargame_id).first()
        if found is None:
            raise errors.NotFound(code="not_found", path="wargame")
        if not moved:
            raise errors.Conflict(code="stale_revision", params={"current_revision": found.revision})
        held = latest(found)
        if docker_of(given["document"]) != docker_of(held.document if held else {}) and being_checked(wargame_id):
            raise errors.Conflict(code="check_running")
        named(found, given["wargame"])
        found.save(update_fields=["name", "lead", "about"])
        document = checked({**given, "document": carried_over(given["document"], held.document if held else None)})[
            "document"]
        if held is None or held.document != document:
            versioned(found, document, author)
    return found


def delete(wargame_id: str) -> bool:
    with transaction.atomic():
        found = stored().select_for_update().filter(pk=wargame_id).first()
        if found is None:
            raise errors.NotFound(code="not_found", path="wargame")
        if baked_or_booted(found.pk):
            raise errors.Conflict(code="in_use")
        problems_deleted(found)
        used, from_docker = ever_used(found), found.versions.filter(document__has_key="docker").exists()
        if used:
            Wargame.objects.filter(pk=found.pk).update(deleted=timezone.now())
        else:
            removed(found)
    if not used:
        probes_cleared(wargame_id)
    forget()
    return from_docker


def held_until_commit(wargame_id: str, path: str, needs_passed: bool = True) -> Wargame:
    found = stored().select_for_update().filter(pk=wargame_id).first()
    if found is None or (needs_passed and latest_passed(found) is None):
        raise refusal(wargame_id, path)
    return found


def import_document(doc: object, author=None, into: str | None = None) -> Wargame:
    found = imported(checked(doc), author, into)
    forget()
    return found


def imported(given: Mapping[str, Any], author, into: str | None) -> Wargame:
    if not into:
        return created(given, author)
    with transaction.atomic():
        found = stored().select_for_update().filter(pk=into).first()
        if found is None:
            raise errors.NotFound(code="not_found", path="into")
        if found.versions.exists():
            raise errors.Conflict(code="conflict", path="into")
        named(found, given["wargame"])
        found.revision += 1
        found.save(update_fields=["name", "lead", "about", "revision"])
        versioned(found, carried_over(given["document"], None), author)
    return found


def version_part(version: WargameVersion | None) -> dict[str, Any] | None:
    if version is None:
        return None
    return {"number": version.number, "saved": version.saved,
            "author": version.author.username if version.author else (version.author_name or None),
            "check_state": version.check_state, "check_result": version.check_result}


def summary(found: Wargame) -> dict[str, Any]:
    passed = latest_passed(found)
    return {"id": found.pk, **wargame_part(found), "site": site_name(found.pk), "revision": found.revision,
            "version": version_part(latest(found)), "passed_version": passed.number if passed else None,
            "ready_ranges": found.ready_ranges}


def starting_ids_rules(found: Wargame) -> str:
    version = latest_passed(found) or latest(found)
    return str(version.document.get("ids_rules") or "") if version else ""


def document(found: Wargame) -> dict[str, Any]:
    version = latest(found)
    return {**summary(found), "document": version.document if version else None}


def listed(include_deleted: bool = False) -> list[Wargame]:
    held = {found.pk: found for found in (Wargame.objects.all() if include_deleted else stored())}
    return [held[wargame_id] for wargame_id in in_number_order(held)]

