import copy

import pytest

from cr.config import SITE_PORTS, WafConfig
from domain.wargames import export_errors
from tests.shape import refused
from tests.training.content.conftest import RECORDED, REPO, example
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
    board, corp = stored.usable()

    assert (board.id, board.judge_files, board.version) == ("w1", ("reset",), 1)
    assert (corp.id, corp.judge_files) == ("w2", ("check",))
    assert board.hosts == ("w1.range.fsl.aps.or.kr",) and corp.hosts == ("w2.range.fsl.aps.or.kr",)
    assert (board.public_url, corp.public_url) == ("http://w1.range.fsl.aps.or.kr", "http://w2.range.fsl.aps.or.kr")
    assert board.name == example("w1")["wargame"]["name"] and board.lead == example("w1")["wargame"]["lead"]
    assert {"board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"} == {
        objective.key for objective in board.objectives}
    assert board.case("board-sqli-orderby-sqlmap").kind == "tool"
    assert board.case("board-sqli-search").malicious is True


def test_the_limit_req_floor_comes_from_the_common_customers_file_for_every_wargame_with_benign_requests(db):
    board, corp = stored.usable()

    assert (board.limit_floor_rpm, corp.limit_floor_rpm) == (90, 90), (
        "nine of the twelve customers come from kr at one request a second between them, on every wargame")
    assert (board.limit_floor_burst, corp.limit_floor_burst) == (4, 4)


def test_a_wargame_with_no_benign_requests_has_no_customers_and_no_floor(tmp_path):
    document = {**example("w2")["document"], "benign_requests": []}

    corp = catalog.built("w2", 1, document, tmp_path)

    assert corp.benign_cases == ()
    assert (corp.limit_floor_rpm, corp.limit_floor_burst) == (None, None)


def test_the_example_wargames_list_their_benign_requests_in_their_own_data(db):
    board, corp = stored.usable()

    assert corp.benign_cases == (
        "corp-normal-home", "corp-normal-registration-page", "corp-normal-search", "corp-normal-registration",
        "corp-normal-search-careers", "corp-normal-registration-korean-name",
        "corp-normal-registration-strong-password"), "user-orders #189: customers visit w2"
    assert board.benign_cases == tuple(case.name for case in board.cases if not case.malicious and not case.tool_case)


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


def test_the_probe_manifest_marks_its_cases_recorded(source, db):
    assert stored.read("w1").recorded == frozenset(RECORDED)
    assert stored.read("w2").recorded == frozenset()


def test_each_objective_keeps_the_judge_it_names_the_rule_that_judge_reads_and_the_attacks_aimed_at_it(db):
    board, corp = stored.read("w1"), stored.read("w2")

    assert {tier.key: tier.rule for tier in board.objectives}["board-auth-user-admin"] == {
        "judge": "values_account", "account": "admin", "cases": DUMPS}
    assert {tier.key: tier.rule for tier in board.objectives}["board-auth-user-partial"] == {
        "judge": "values_any", "min_matched": 1, "cases": DUMPS}
    assert {tier.key: tier.rule for tier in corp.objectives}["corp-rogue-admin"] == {
        "judge": "check", "check": "rogue_admin", "cases": ["corp-rogue-admin"]}


def test_an_objective_no_attack_aims_at_carries_no_cases(tmp_path):
    document = copy.deepcopy(example("w1")["document"])
    for entry in document["attack_requests"]:
        entry["objectives"] = []

    board = catalog.built("w1", 1, document, tmp_path)

    assert [tier.rule for tier in board.objectives] == [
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
    assert catalog.built("w2", 1, {**example("w2")["document"], "missions": []}, tmp_path).missions == ()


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

    corp = catalog.built("w2", 1, document, tmp_path)
    assert (corp.target_image, corp.port, corp.ids_rules) == ("5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11", 8443, rules)


def test_staff_list_the_stored_wargames_with_their_versions(source, as_staff):
    listed = as_staff.get("/api/staff/wargames/").json()

    assert [wargame["id"] for wargame in listed] == ["w1", "w2"]
    board = listed[0]
    assert {key: value for key, value in board.items() if key not in ("version", "probes")} == {
        "id": "w1", **example("w1")["wargame"], "revision": 1, "passed_version": 1, "deleted": None,
        "waf_files": list(WafConfig().files)}
    assert {key: value for key, value in board["version"].items() if key != "saved"} == {
        "number": 1, "author": None, "check_state": "passed", "check_result": {"passed_by": "import"}}
    assert board["probes"]["recorded"] == len(RECORDED)


def test_a_learner_is_refused_the_wargame_list(source, as_learner):
    refused(as_learner.get("/api/staff/wargames/"), 403, "not_staff")


def test_a_broken_probe_manifest_is_a_server_fault_not_the_staff_member_s(source, as_staff):
    (source / "wargames" / "w1" / "probes" / "manifest.json").write_text("{}")
    stored.forget()

    refused(as_staff.get("/api/staff/wargames/"), 500, "server_error")
