from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from domain.ids_rules import malformed_at
from domain.missions import KEY, step_errors
from domain.problems import BODY_MAX, SUMMARY_MAX
from domain.problems import text_errors as wording_errors
from domain.types import FieldError

WARGAME_KEYS = ("name", "lead", "about")
EXPORT_KEYS = ("wargame", "document")
DOCUMENT_KEYS = ("image", "docker", "port", "judge_files", "ids_rules", "objectives", "benign_requests",
                 "attack_requests", "missions")
DOCKER_IMAGE = re.compile(r"[a-z0-9][a-zA-Z0-9._/:@-]{0,199}")
DEFAULT_PORT = 80
RESET, CHECK = "reset", "check"
JUDGE_FILES = (RESET, CHECK)
VALUES_ANY, VALUES_ACCOUNT, VALUES_ALL = "values_any", "values_account", "values_all"
JUDGES = {VALUES_ANY: RESET, VALUES_ACCOUNT: RESET, VALUES_ALL: RESET, CHECK: CHECK}
JUDGE_PARAMETERS = {VALUES_ANY: "min_matched", VALUES_ACCOUNT: "account", VALUES_ALL: "coverage", CHECK: "check"}
OBJECTIVE_KEYS = ("key", "name", "judge", *JUDGE_PARAMETERS.values())
METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
HTTP_KEYS = ("method", "path", "params", "data", "json", "headers", "prefetch")
PREFETCH_KEYS = ("from", "pattern")
SHARED_REQUEST_KEYS = ("name", "title", "correlation", "request", "timeout")
BENIGN_KEYS = (*SHARED_REQUEST_KEYS, "expected_status", "expected_text")
ATTACK_KEYS = (*SHARED_REQUEST_KEYS, "expect", "tool", "args", "objectives")
CORRELATIONS = ("marker", "window")
CASE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
STATUS_LOWEST, STATUS_HIGHEST = 100, 599
ANSWERED_BELOW = 400
BENIGN, ATTACK = "benign", "attack"
TRIED_KINDS = (BENIGN, ATTACK)
TRIED_NAME = "tried"
EXPECT_MAX = 200
TOOL_MAX = 32
BOX_TOOLS = ("curl", "dirb", "ffuf", "gobuster", "hydra", "nikto", "nmap", "sqlmap", "whatweb")
MARKED_TOOLS = ("curl", "sqlmap")
WARGAME_NAME_MAX = WARGAME_LEAD_MAX = 200


def text_errors(given: Mapping, name: str, at: str, required: bool = False,
                longest: int | None = None) -> list[FieldError]:
    value = given.get(name)
    if value is None and not required:
        return []
    if not isinstance(value, str):
        return [FieldError(f"{at}{name}", "required" if required and value is None else "not_a_text")]
    if required and not value.strip():
        return [FieldError(f"{at}{name}", "required")]
    if longest is not None and len(value) > longest:
        return [FieldError(f"{at}{name}", "max_length", (("max", longest),))]
    return []


def unknown(given: Mapping, known: Sequence[str], at: str) -> list[FieldError]:
    return [FieldError(f"{at}{name}", "unknown_field", (("choices", tuple(known)),)) for name in given
            if name not in known]


def wargame_errors(given: object) -> list[FieldError]:
    if not isinstance(given, Mapping):
        return [FieldError("wargame", "required" if given is None else "not_an_object")]
    return (unknown(given, WARGAME_KEYS, "wargame.")
            + text_errors(given, "name", "wargame.", required=True, longest=WARGAME_NAME_MAX)
            + text_errors(given, "lead", "wargame.", longest=WARGAME_LEAD_MAX) + text_errors(given, "about", "wargame."))


def export_errors(given: object, ports: Sequence[int]) -> list[FieldError]:
    if not isinstance(given, Mapping):
        return [FieldError("", "not_an_object")]
    named, doc = given.get("wargame"), given.get("document")
    refused = wargame_errors(named)
    if not refused and isinstance(doc, Mapping) and "docker" in doc:
        refused = problem_text_errors(named)
    return refused + document_errors(doc, ports, "document.") + unknown(given, EXPORT_KEYS, "")


def problem_text_errors(named: Mapping) -> list[FieldError]:
    errors = []
    for name, most in (("name", None), ("lead", SUMMARY_MAX), ("about", BODY_MAX)):
        text = str(named.get(name) or "")
        errors += wording_errors(f"wargame.{name}", text, most) if text.strip() else [
            FieldError(f"wargame.{name}", "required")]
    return errors


def document_errors(doc: object, ports: Sequence[int], at: str = "") -> list[FieldError]:
    if not isinstance(doc, Mapping):
        return [FieldError(at.rstrip("."), "required" if doc is None else "not_an_object")]
    judged = judge_files_of(doc)
    judge_files_hold = not judge_file_errors(doc.get("judge_files"), at)
    errors = unknown(doc, DOCUMENT_KEYS, at)
    errors += text_errors(doc, "image", at, required="docker" not in doc)
    errors += docker_errors(doc, at) if "docker" in doc else []
    errors += port_errors(doc.get("port", DEFAULT_PORT), (DEFAULT_PORT,) if "docker" in doc else ports, at)
    errors += judge_file_errors(doc.get("judge_files"), at)
    errors += ids_rule_errors(doc.get("ids_rules", ""), f"{at}ids_rules")
    errors += objective_errors(doc.get("objectives"), judged if judge_files_hold else JUDGE_FILES, at)
    names: set[str] = set()
    errors += request_errors(doc.get("benign_requests", []), f"{at}benign_requests", names, BENIGN_KEYS, set())
    errors += request_errors(doc.get("attack_requests", []), f"{at}attack_requests", names, ATTACK_KEYS,
                             objective_keys(doc))
    errors += step_errors(doc.get("missions", []), f"{at}missions", RESET in judged)
    return errors


def docker_errors(doc: Mapping, at: str) -> list[FieldError]:
    given = doc["docker"]
    return [] if isinstance(given, str) and DOCKER_IMAGE.fullmatch(given) else [
        FieldError(f"{at}docker", "not_a_docker_image")]


def judge_files_of(doc: Mapping) -> tuple[str, ...]:
    given = doc.get("judge_files")
    listed = given if isinstance(given, list) else []
    return tuple(one for one in JUDGE_FILES if one in listed)


def port_errors(port: object, ports: Sequence[int], at: str) -> list[FieldError]:
    if isinstance(port, bool) or not isinstance(port, int) or port not in ports:
        return [FieldError(f"{at}port", "invalid_choice", (("choices", tuple(ports)),))]
    return []


def judge_file_errors(given: object, at: str) -> list[FieldError]:
    if not isinstance(given, list) or not given:
        return [FieldError(f"{at}judge_files", "required", (("choices", JUDGE_FILES),))]
    errors = [FieldError(f"{at}judge_files[{index}]", "invalid_choice", (("choices", JUDGE_FILES),))
              for index, one in enumerate(given) if one not in JUDGE_FILES]
    if not errors and len(set(given)) != len(given):
        errors.append(FieldError(f"{at}judge_files", "duplicate_key"))
    return errors


def ids_rule_errors(given: object, path: str) -> list[FieldError]:
    if not isinstance(given, str):
        return [FieldError(path, "not_a_text")]
    line = malformed_at(given)
    return [] if line is None else [FieldError(path, "ids_rule_form", (("line", line),))]


def objective_keys(doc: Mapping) -> set[str]:
    listed = doc.get("objectives")
    return {one["key"] for one in listed if isinstance(one, Mapping) and isinstance(one.get("key"), str)} \
        if isinstance(listed, list) else set()


def objective_errors(given: object, judged: tuple[str, ...], at: str) -> list[FieldError]:
    if not isinstance(given, list) or not given:
        return [FieldError(f"{at}objectives", "required" if not given else "not_a_list")]
    errors: list[FieldError] = []
    keys: set[str] = set()
    checks: set[str] = set()
    for index, objective in enumerate(given):
        here = f"{at}objectives[{index}]."
        if not isinstance(objective, Mapping):
            errors.append(FieldError(here.rstrip("."), "not_an_object"))
            continue
        errors += unknown(objective, OBJECTIVE_KEYS, here)
        key = objective.get("key")
        if not isinstance(key, str) or not KEY.fullmatch(key):
            errors.append(FieldError(f"{here}key", "not_a_key"))
        elif key in keys:
            errors.append(FieldError(f"{here}key", "duplicate_key"))
        else:
            keys.add(key)
        errors += text_errors(objective, "name", here, required=True)
        errors += judged_errors(objective, judged, here, checks)
    return errors


def judged_errors(objective: Mapping, judged: tuple[str, ...], here: str, checks: set[str]) -> list[FieldError]:
    judge = objective.get("judge")
    if judge not in JUDGES:
        return [FieldError(f"{here}judge", "invalid_choice", (("choices", tuple(JUDGES)),))]
    errors = [FieldError(f"{here}{name}", "unknown_field") for name in JUDGE_PARAMETERS.values()
              if name in objective and name != JUDGE_PARAMETERS[judge]]
    if JUDGES[judge] not in judged:
        errors.append(FieldError(f"{here}judge", "invalid_choice",
                                 (("choices", tuple(one for one, file in JUDGES.items() if file in judged)),)))
    value = objective.get(JUDGE_PARAMETERS[judge])
    if judge == VALUES_ANY:
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
            errors.append(FieldError(f"{here}min_matched", "not_a_positive_integer"))
    elif judge == VALUES_ALL:
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 1):
            errors.append(FieldError(f"{here}coverage", "not_a_share"))
    elif not isinstance(value, str) or not value.strip():
        errors.append(FieldError(f"{here}{JUDGE_PARAMETERS[judge]}", "required"))
    elif judge == CHECK:
        if value in checks:
            errors.append(FieldError(f"{here}check", "duplicate_key"))
        checks.add(value)
    return errors


def request_errors(given: object, at: str, names: set[str], known: Sequence[str],
                   objectives: set[str]) -> list[FieldError]:
    if not isinstance(given, list):
        return [FieldError(at, "not_a_list")]
    errors: list[FieldError] = []
    for index, entry in enumerate(given):
        errors += entry_errors(entry, f"{at}[{index}]", names, known, objectives)
    return errors


def entry_errors(entry: object, here: str, names: set[str], known: Sequence[str],
                 objectives: set[str]) -> list[FieldError]:
    if not isinstance(entry, Mapping):
        return [FieldError(here, "not_an_object")]
    errors = unknown(entry, known, f"{here}.")
    name = entry.get("name")
    if not isinstance(name, str) or not CASE_NAME.fullmatch(name):
        errors.append(FieldError(f"{here}.name", "not_a_key"))
    elif name in names:
        errors.append(FieldError(f"{here}.name", "duplicate_key"))
    else:
        names.add(name)
    errors += text_errors(entry, "title", f"{here}.")
    if entry.get("correlation", "marker") not in CORRELATIONS:
        errors.append(FieldError(f"{here}.correlation", "invalid_choice", (("choices", CORRELATIONS),)))
    timeout = entry.get("timeout")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
        errors.append(FieldError(f"{here}.timeout", "min_value"))
    if "objectives" in known:
        errors += attack_errors(entry, here, objectives)
    else:
        errors += http_errors(entry.get("request"), f"{here}.request")
        errors += expected_errors(entry, here)
    return errors


def expected_errors(entry: Mapping, here: str) -> list[FieldError]:
    errors = []
    status = entry.get("expected_status")
    if status is not None:
        if isinstance(status, bool) or not isinstance(status, int):
            errors.append(FieldError(f"{here}.expected_status", "invalid"))
        elif status < STATUS_LOWEST:
            errors.append(FieldError(f"{here}.expected_status", "min_value", (("min", STATUS_LOWEST),)))
        elif status > STATUS_HIGHEST:
            errors.append(FieldError(f"{here}.expected_status", "max_value", (("max", STATUS_HIGHEST),)))
    text = entry.get("expected_text")
    if text == "":
        errors.append(FieldError(f"{here}.expected_text", "blank"))
    else:
        errors += text_errors(entry, "expected_text", f"{here}.")
    return errors


def benign_answered(entry: Mapping, status: int, text: str) -> bool:
    wanted = entry.get("expected_status")
    status_held = status == wanted if wanted is not None else 0 < status < ANSWERED_BELOW
    return status_held and str(entry.get("expected_text") or "") in (text or "")


def tried_errors(kind: object, entry: object, doc: Mapping) -> list[FieldError]:
    if kind not in TRIED_KINDS:
        return [FieldError("kind", "invalid_choice", (("choices", TRIED_KINDS),))]
    named = {"name": TRIED_NAME, **entry} if isinstance(entry, Mapping) else entry
    known = ATTACK_KEYS if kind == ATTACK else BENIGN_KEYS
    return entry_errors(named, "entry", set(), known, objective_keys(doc))


def attack_errors(entry: Mapping, here: str, objectives: set[str]) -> list[FieldError]:
    expect = entry.get("expect")
    errors = [FieldError(f"{here}.expect", "required")] if isinstance(expect, str) and not expect.strip() else (
        text_errors(entry, "expect", f"{here}.", longest=EXPECT_MAX))
    runs_tool = "tool" in entry
    if runs_tool == ("request" in entry):
        errors.append(FieldError(here, "invalid", (("needs", ("request", "tool")),)))
    elif runs_tool:
        tool_errors = text_errors(entry, "tool", f"{here}.", required=True, longest=TOOL_MAX)
        if not tool_errors and entry["tool"] not in MARKED_TOOLS:
            tool_errors.append(FieldError(f"{here}.tool", "invalid_choice", (("choices", MARKED_TOOLS),)))
        errors += tool_errors
        args = entry.get("args", [])
        if not isinstance(args, list) or not all(isinstance(one, str) for one in args):
            errors.append(FieldError(f"{here}.args", "not_a_list"))
    else:
        errors += http_errors(entry.get("request"), f"{here}.request")
        if "args" in entry:
            errors.append(FieldError(f"{here}.args", "unknown_field"))
    aimed = entry.get("objectives", [])
    if not isinstance(aimed, list):
        return errors + [FieldError(f"{here}.objectives", "not_a_list")]
    errors += [FieldError(f"{here}.objectives[{index}]", "invalid_choice", (("choices", tuple(sorted(objectives))),))
               for index, key in enumerate(aimed) if key not in objectives]
    if len(set(map(str, aimed))) != len(aimed):
        errors.append(FieldError(f"{here}.objectives", "duplicate_key"))
    return errors


def http_errors(given: object, at: str) -> list[FieldError]:
    if not isinstance(given, Mapping):
        return [FieldError(at, "required" if given is None else "not_an_object")]
    errors = unknown(given, HTTP_KEYS, f"{at}.")
    if given.get("method", "GET") not in METHODS:
        errors.append(FieldError(f"{at}.method", "invalid_choice", (("choices", METHODS),)))
    errors += path_errors(given.get("path"), f"{at}.path")
    for name in ("params", "data", "headers", "prefetch"):
        if name in given and not isinstance(given[name], Mapping):
            errors.append(FieldError(f"{at}.{name}", "not_an_object"))
    if isinstance(given.get("prefetch"), Mapping):
        errors += prefetch_errors(given["prefetch"], f"{at}.prefetch")
    return errors


def path_errors(path: object, at: str) -> list[FieldError]:
    if path is None:
        return [FieldError(at, "required")]
    if not isinstance(path, str) or not path.startswith("/") or any(ord(char) <= 0x20 for char in path):
        return [FieldError(at, "not_a_path")]
    return []


def prefetch_errors(given: Mapping, at: str) -> list[FieldError]:
    errors = unknown(given, PREFETCH_KEYS, f"{at}.") + path_errors(given.get("from"), f"{at}.from")
    pattern = given.get("pattern")
    if pattern is None:
        return errors + [FieldError(f"{at}.pattern", "required")]
    try:
        taken = re.compile(pattern).groups if isinstance(pattern, str) else 0
    except re.error:
        taken = 0
    return errors + ([] if taken else [FieldError(f"{at}.pattern", "not_a_pattern")])


def round_cases(doc: Mapping) -> list[dict]:
    attacks = [{**{name: value for name, value in entry.items() if name != "objectives"}, "malicious": True}
               for entry in doc.get("attack_requests") or ()]
    benign = [{**entry, "malicious": False} for entry in doc.get("benign_requests") or ()]
    return attacks + benign


def benign_names(doc: Mapping) -> tuple[str, ...]:
    return tuple(entry["name"] for entry in doc.get("benign_requests") or ())


def aimed_at(doc: Mapping) -> dict[str, tuple[str, ...]]:
    return {objective["key"]: tuple(entry["name"] for entry in doc.get("attack_requests") or ()
                                    if objective["key"] in (entry.get("objectives") or ()))
            for objective in doc.get("objectives") or ()}
