import copy

import pytest

from cr.config import SITE_PORTS, WafConfig
from domain.wargames import export_errors
from tests.shape import refused
from tests.training.content.conftest import REPO, example
from training.content import catalog
from training.content import wargames as stored
from training.models import WargameVersion

DUMPS = ["board-sqli-orderby-sqlmap", "board-sqli-orderby-sqlmap-skip-waf", "board-sqli-orderby-sqlmap-tamper",
         "board-sqli-orderby-sqlmap-versioned"]


def test_every_example_wargame_is_one_export_document_the_checks_pass():
    folders = sorted(path.name for path in (REPO / "wargames").iterdir() if path.is_dir())

    assert folders == ["w1", "w2"]
    for wargame in folders:
        assert not (REPO / "wargames" / wargame / "wargame.yaml").exists()
        assert export_errors(example(wargame), SITE_PORTS) == [], wargame
    assert not (REPO / "cases").exists(), "the requests live in each wargame's own document"


def test_the_store_holds_the_example_wargames_by_number(db):
    w1, w2 = stored.usable()

    assert (w1.id, w1.judge_files, w1.version) == ("w1", ("reset",), 1)
    assert (w2.id, w2.judge_files) == ("w2", ("check",))
    assert w1.hosts == ("w1.range.fsl.aps.or.kr",) and w2.hosts == ("w2.range.fsl.aps.or.kr",)
    assert (w1.public_url, w2.public_url) == ("https://w1.range.fsl.aps.or.kr", "https://w2.range.fsl.aps.or.kr")
    assert w1.name == example("w1")["wargame"]["name"] and w1.lead == example("w1")["wargame"]["lead"]
    assert {"board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"} == {
        objective.key for objective in w1.objectives}
    assert w1.case("board-sqli-orderby-sqlmap").kind == "tool"
    assert w1.case("board-sqli-search").malicious is True


def test_the_limit_req_floor_comes_from_the_common_customers_file_for_every_wargame_with_benign_requests(db):
    w1, w2 = stored.usable()

    assert (w1.limit_floor_rpm, w2.limit_floor_rpm) == (90, 90), (
        "nine of the twelve customers come from kr at one request a second between them, on every wargame")
    assert (w1.limit_floor_burst, w2.limit_floor_burst) == (4, 4)


def test_a_wargame_with_no_benign_requests_has_no_customers_and_no_floor(tmp_path):
    document = {**example("w2")["document"], "benign_requests": []}

    w2 = catalog.built("w2", 1, document)

    assert w2.benign_cases == ()
    assert (w2.limit_floor_rpm, w2.limit_floor_burst) == (None, None)


def test_the_example_wargames_list_their_benign_requests_in_their_own_data(db):
    w1, w2 = stored.usable()

    assert w2.benign_cases == (
        "corp-normal-home", "corp-normal-registration-page", "corp-normal-search", "corp-normal-registration",
        "corp-normal-search-careers", "corp-normal-registration-korean-name",
        "corp-normal-registration-strong-password"), "user-orders #189: customers visit w2"
    assert w1.benign_cases == tuple(case.name for case in w1.cases if not case.malicious and not case.tool_case)


def test_the_common_customers_file_is_read_and_checked():
    declared = catalog.customer_traffic()

    assert (declared["users"], declared["rate"]) == (12, 1.0)
    assert not {"accounts", "posts", "searches", "comments", "profiles", "default_profile"} & set(declared)


def test_the_burst_floor_counts_the_flows_the_customers_program_keeps_going():
    import importlib.util

    from domain.traffic import customer_workers

    spec = importlib.util.spec_from_file_location("customers", REPO / "deploy/roles/infra/customers.py")
    program = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(program)
    for rate in (0.5, 1.0, 2.5, 40.0):
        held = program.Customers.__new__(program.Customers)
        held.plan = {"rate": rate}
        assert held.wanted() == customer_workers({"rate": rate})


KEPT_BENIGN = {
    "w1": {"board-normal-search", "board-normal-search-with-apostrophe", "board-normal-post-list",
           "board-normal-sort", "board-normal-search-korean", "board-normal-comment", "board-normal-login-jiwoo",
           "board-normal-login-minseo", "board-normal-post-detail"},
    "w2": {"corp-normal-home", "corp-normal-registration-page", "corp-normal-search", "corp-normal-registration"},
}


@pytest.mark.parametrize("wargame_id", sorted(KEPT_BENIGN))
def test_every_wargame_keeps_its_named_benign_cases(db, wargame_id):
    wargame = stored.read(wargame_id)

    assert KEPT_BENIGN[wargame_id] <= set(wargame.benign_cases), (
        "the benign cases are what the rule test replays; deleting one lets a rule that blocks everything go live")


def test_each_objective_keeps_the_judge_it_names_the_rule_that_judge_reads_and_the_attacks_aimed_at_it(db):
    w1, w2 = stored.read("w1"), stored.read("w2")

    assert {tier.key: tier.rule for tier in w1.objectives}["board-auth-user-admin"] == {
        "judge": "values_account", "account": "admin", "cases": DUMPS}
    assert {tier.key: tier.rule for tier in w1.objectives}["board-auth-user-partial"] == {
        "judge": "values_any", "min_matched": 1, "cases": DUMPS}
    assert {tier.key: tier.rule for tier in w2.objectives}["corp-rogue-admin"] == {
        "judge": "check", "check": "rogue_admin", "cases": ["corp-rogue-admin"]}


def test_an_objective_no_attack_aims_at_carries_no_cases(tmp_path):
    document = copy.deepcopy(example("w1")["document"])
    for entry in document["attack_requests"]:
        entry["objectives"] = []

    w1 = catalog.built("w1", 1, document)

    assert [tier.rule for tier in w1.objectives] == [
        {"judge": "values_any", "min_matched": 1}, {"judge": "values_account", "account": "admin"},
        {"judge": "values_all", "coverage": 1.0}]


def test_an_unchanged_version_is_built_once(db, monkeypatch):
    first = stored.read("w1")

    assert stored.read("w1") is first, (
        "defence_state reads the catalog on every call; checking the document each time costs every read")
    monkeypatch.setattr(stored, "RECHECK_SECONDS", 0)
    assert stored.read("w1") is not first and stored.read("w1") == first


def test_the_wargame_steps_come_from_its_document(db):
    steps = stored.read("w1").missions

    assert steps[0] == {"key": "visit", "name": steps[0]["name"], "check": "request /"}
    assert {step["check"].split(" ")[0] for step in steps} == {"request", "command", "loot"}


def test_a_wargame_without_steps_has_none(tmp_path):
    assert catalog.built("w2", 1, {**example("w2")["document"], "missions": []}).missions == ()


def test_a_stored_version_the_checks_refuse_is_a_server_fault(db, as_staff):
    version = WargameVersion.objects.get(wargame_id="w2")
    version.document = {**version.document, "missions": [{"key": "loot", "name": "hand in", "check": "loot"}]}
    version.save()
    stored.forget()

    with pytest.raises(catalog.CatalogBroken, match=r"w2 version 1: missions\[0\].check loot_not_taken"):
        stored.read("w2")


def test_the_example_wargames_name_their_own_target_image_port_80_and_their_starting_ids_rules(db):
    for wargame in stored.usable():
        assert wargame.target_image and wargame.port == 80 and "alert http" in wargame.ids_rules, wargame.id


def test_a_wargame_reads_its_own_target_image_port_and_starting_ids_rules(tmp_path):
    rules = 'alert http any any -> any any (msg:"x"; sid:9100001; rev:1;)\n'
    document = {**example("w2")["document"], "image": "5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11", "port": 8443,
                "ids_rules": rules}

    w2 = catalog.built("w2", 1, document)
    assert (w2.target_image, w2.port, w2.ids_rules) == ("5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11", 8443, rules)


def test_staff_list_the_stored_wargames_with_their_versions(source, as_staff):
    listed = as_staff.get("/api/staff/wargames/").json()

    assert [wargame["id"] for wargame in listed] == ["w1", "w2"]
    w1 = listed[0]
    assert {key: value for key, value in w1.items() if key != "version"} == {
        "id": "w1", **example("w1")["wargame"], "site": "w1.range.fsl.aps.or.kr", "revision": 1, "passed_version": 1, "ready_ranges": 1,
        "deleted": None,
        "waf_files": [*WafConfig().files[1:], WafConfig().files[0]], "ids_rules": example("w1")["document"]["ids_rules"]}
    assert {key: value for key, value in w1["version"].items() if key != "saved"} == {
        "number": 1, "author": None, "check_state": "passed", "check_result": None}


def test_a_learner_is_refused_the_wargame_list(source, as_learner):
    refused(as_learner.get("/api/staff/wargames/"), 403, "not_staff")
