import pytest

from testing import factories
from tests import examples
from training.content import catalog, problems, wargames
from training.models import Problem

STEPS = [{"key": "probe", "name": "probe the admin page", "check": "request /admin/"}]
BARE = {
    "port": 8443, "judge_files": ["reset"], "benign_requests": [], "missions": [],
    "objectives": [{"key": "some", "name": "Some", "judge": "values_any"},
                   {"key": "admin", "name": "Admin", "judge": "values_account", "account": "admin"},
                   {"key": "whole", "name": "Whole", "judge": "values_all"}],
    "attack_requests": [{"name": "dump", "title": "Dump", "tool": "sqlmap", "args": ["-u", "{target}/"],
                         "expect": "SQL", "objectives": ["some"]}]}


def frozen(as_staff, document) -> dict:
    answer = as_staff.post("/api/staff/problems/", document, format="json")
    assert answer.status_code == 201, answer.content
    return problems.snapshot(Problem.objects.get(pk=answer.json()["problem"]["id"]))


@pytest.mark.parametrize("own, played", [(STEPS, STEPS), ([], []), (None, examples.document("w1")["missions"])],
                         ids=["its own steps", "no steps", "the wargame's steps"])
def test_a_round_freezes_its_problem_and_the_version_of_the_wargame_it_plays(as_staff, own, played):
    document = examples.document("w1")

    found = frozen(as_staff, factories.round_problem({"side": "both"}, bot_steps=["1", "2"], missions=own))

    assert found["problem"].pop("id")
    assert [one["key"] for one in found["objectives"]] == [one["key"] for one in document["objectives"]]
    assert found == {
        "problem": {"side": "both", "title": "Placeholder round", "summary": "Placeholder summary",
                    "body": "Placeholder body", "revision": 1},
        "wargame": {"id": "w1", "name": examples.exported("w1")["wargame"]["name"], "version": 1,
                    "image": document["image"], "port": 80, "public_url": "https://w1.range.fsl.aps.or.kr",
                    "hosts": ["w1.range.fsl.aps.or.kr"], "judge_files": ["reset"]},
        "start_posture": {"suricata_rules": "", "waf_files": factories.WAF_FILES},
        "objectives": found["objectives"], "cases": examples.cases("w1"), "missions": played,
        "round": {"time_limit_s": 900, "bot_steps": ["1", "2"], "missions": own,
                  "matchups": ["def_vs_bot", "atk_vs_bot"], "benign_cases": list(examples.benign_names("w1")),
                  "limit_floor_rpm": 90, "limit_floor_burst": 4}}


def test_a_wargame_with_no_customers_and_no_steps_freezes_no_floor_and_what_each_judge_reads(as_staff):
    examples.stored_as("w2", **BARE)

    found = frozen(as_staff, factories.round_problem({"wargame": "w2", "side": "attack"}))

    assert (found["wargame"]["version"], found["wargame"]["port"]) == (2, 8443)
    assert [(one["key"], one["rule"]) for one in found["objectives"]] == [
        ("some", {"judge": "values_any", "min_matched": 1, "cases": ["dump"]}),
        ("admin", {"judge": "values_account", "account": "admin"}),
        ("whole", {"judge": "values_all", "coverage": 1.0})]
    assert [case["name"] for case in found["cases"]] == ["dump"] and found["missions"] == []
    assert {key: found["round"][key] for key in ("benign_cases", "limit_floor_rpm", "limit_floor_burst")} == {
        "benign_cases": [], "limit_floor_rpm": None, "limit_floor_burst": None}


def test_a_stored_version_the_checks_refuse_since_is_named_and_never_played(db):
    broken = examples.stored_as("w2", port=22)

    with pytest.raises(catalog.CatalogBroken, match=f"w2 version {broken.number}: port invalid_choice"):
        wargames.read("w2")
