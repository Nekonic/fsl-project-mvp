import pytest
import yaml

from cr.config import WafConfig
from tests.shape import refused
from tests.training.content.conftest import RECORDED, REPO
from training.content import catalog


def test_every_wargame_folder_declares_its_wargame_yaml():
    folders = sorted(path.name for path in (REPO / "wargames").iterdir() if path.is_dir())

    assert catalog.wargame_ids(REPO) == folders == ["w1", "w2"]


def test_each_wargame_names_an_app_of_apps_and_writes_no_site_name():
    for wargame in catalog.wargames(REPO):
        declared = yaml.safe_load((REPO / "wargames" / wargame.id / "wargame.yaml").read_text())
        assert (REPO / "apps" / wargame.app / "Dockerfile").is_file(), wargame.id
        assert not {"hosts", "public_url"} & set(declared), "the site name is computed from the id"


def test_the_catalog_reads_board_and_corp_from_the_repo():
    board, corp = catalog.wargames(REPO)

    assert (board.id, board.judge_files, board.case_file) == ("w1", ("reset",), "board.yaml")
    assert (corp.id, corp.judge_files, corp.case_file) == ("w2", ("check",), "corp.yaml")
    assert board.hosts == ("w1.range.fsl.aps.or.kr",) and corp.hosts == ("w2.range.fsl.aps.or.kr",)
    assert (board.public_url, corp.public_url) == ("http://w1.range.fsl.aps.or.kr", "http://w2.range.fsl.aps.or.kr")
    assert {"board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"} == {
        objective.key for objective in board.objectives}
    assert board.case("board-sqli-orderby-sqlmap").kind == "tool"
    assert board.case("board-sqli-search").malicious is True


def test_the_limit_req_floor_comes_from_the_common_customers_file_for_every_wargame_with_benign_requests():
    board, corp = catalog.wargames(REPO)

    assert (board.limit_floor_rpm, corp.limit_floor_rpm) == (90, 90), (
        "nine of the twelve customers come from kr at one request a second between them, on every wargame")
    assert (board.limit_floor_burst, corp.limit_floor_burst) == (4, 4)


def test_a_wargame_with_no_benign_requests_has_no_customers_and_no_floor(source):
    rewritten(source, "w2", benign_requests=[])

    corp = catalog.read(source, "w2")

    assert corp.benign_cases == ()
    assert (corp.limit_floor_rpm, corp.limit_floor_burst) == (None, None)


def test_the_example_wargames_list_their_benign_requests_in_their_own_data():
    board, corp = catalog.wargames(REPO)

    assert corp.benign_cases == (
        "corp-normal-home", "corp-normal-registration-page", "corp-normal-search", "corp-normal-registration",
        "corp-normal-search-careers", "corp-normal-registration-korean-name",
        "corp-normal-registration-strong-password"), "user-orders #189: customers visit w2"
    assert board.benign_cases == tuple(case.name for case in board.cases if not case.malicious and not case.tool_case)


@pytest.mark.parametrize("named, said", [
    (["corp-normal-home", "corp-rogue-admin"], "corp-rogue-admin is no benign request"),
    (["corp-normal-nowhere"], "corp-normal-nowhere is no benign request"),
    (["corp-normal-home", "corp-normal-home"], "names corp-normal-home twice"),
    ("corp-normal-home", "benign_requests must list"),
])
def test_a_benign_request_that_is_no_benign_case_of_the_case_file_is_refused_by_name(source, named, said):
    rewritten(source, "w2", benign_requests=named)

    with pytest.raises(catalog.CatalogBroken, match=said):
        catalog.read(source, "w2")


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
def test_every_wargame_keeps_its_named_benign_cases(wargame_id):
    wargame = catalog.read(REPO, wargame_id)

    assert KEPT_BENIGN[wargame_id] <= set(wargame.benign_cases), (
        "the benign cases are what the rule test replays; deleting one lets a rule that blocks everything go live")


def test_the_probe_manifest_marks_its_cases_recorded(source):
    board = catalog.read(source, "w1")
    assert board.recorded == frozenset(RECORDED)
    assert catalog.read(source, "w2").recorded == frozenset()


def rewritten(source, wargame_id, **fields):
    path = source / "wargames" / wargame_id / "wargame.yaml"
    declared = yaml.safe_load(path.read_text())
    declared.update(fields)
    path.write_text(yaml.safe_dump(declared))


@pytest.mark.parametrize("fields, said", [
    ({"id": "other"}, "names id"),
    ({"judge_files": None}, "judge_files must list"),
    ({"case_file": "missing.yaml"}, "missing"),
])
def test_a_broken_wargame_yaml_is_refused_by_name(source, fields, said):
    rewritten(source, "w1", **fields)

    with pytest.raises(catalog.CatalogBroken, match=said):
        catalog.read(source, "w1")


def test_a_case_file_without_a_benign_case_is_refused(source):
    path = source / "cases" / "corp.yaml"
    path.write_text(yaml.safe_dump([case for case in yaml.safe_load(path.read_text()) if case["malicious"]]))

    with pytest.raises(catalog.CatalogBroken, match="no benign case"):
        catalog.read(source, "w2")


def test_a_missing_field_is_named(source):
    path = source / "wargames" / "w2" / "wargame.yaml"
    declared = yaml.safe_load(path.read_text())
    del declared["image"]
    path.write_text(yaml.safe_dump(declared))

    with pytest.raises(catalog.CatalogBroken, match="lacks image"):
        catalog.read(source, "w2")


def test_staff_read_the_wargames_synced_from_the_catalog(source, as_staff):
    listed = as_staff.get("/api/staff/wargames/").json()

    assert [wargame["id"] for wargame in listed] == ["w1", "w2"]
    assert [step["key"] for step in listed[0]["missions"]] == ["visit", "scan", "search", "sqlmap", "loot"]
    assert {key: value for key, value in listed[0].items()
            if key not in ("probes", "cases", "missions")} == {
                         "id": "w1", "app": "board", "title": "Community board", "image": "ghcr.io/nekonic/cr-board",
                         "public_url": "http://w1.range.fsl.aps.or.kr", "hosts": ["w1.range.fsl.aps.or.kr"],
                         "case_file": "board.yaml",
                         "waf_files": list(WafConfig().files),
                         "objectives": [{"key": tier.key, "name": tier.name}
                                        for tier in catalog.read(source, "w1").objectives]}
    assert listed[0]["objectives"]


def test_a_learner_is_refused_the_wargame_list(source, as_learner):
    refused(as_learner.get("/api/staff/wargames/"), 403, "not_staff")


def test_a_broken_catalog_is_a_server_fault_not_the_staff_member_s(source, as_staff):
    (source / "wargames" / "w1" / "probes" / "manifest.json").write_text("{}")

    refused(as_staff.get("/api/staff/wargames/"), 500, "server_error")


def test_an_objective_tier_without_a_key_is_refused_by_name(source):
    path = source / "wargames" / "w1" / "objectives.yaml"
    declared = yaml.safe_load(path.read_text())
    del declared["tiers"][0]["key"]
    path.write_text(yaml.safe_dump(declared, allow_unicode=True))

    with pytest.raises(catalog.CatalogBroken, match="malformed tier"):
        catalog.read(source, "w1")


def test_each_tier_keeps_the_judge_it_names_and_the_rule_that_judge_reads(source):
    board, corp = catalog.read(source, "w1"), catalog.read(source, "w2")

    assert {tier.key: tier.rule for tier in board.objectives}["board-auth-user-admin"] == {
        "judge": "values_account", "account": "admin"}
    assert {tier.key: tier.rule for tier in corp.objectives}["corp-rogue-admin"] == {
        "judge": "check", "check": "rogue_admin", "cases": ["corp-rogue-admin"]}


def test_an_unchanged_wargame_is_parsed_once_and_a_changed_file_is_read_again(source, monkeypatch):
    parsed = []
    parse = yaml.safe_load
    monkeypatch.setattr(catalog.yaml, "safe_load", lambda text: parsed.append(1) or parse(text))
    first = catalog.read(source, "w1")
    once = len(parsed)

    digested = []
    digest = catalog.sources_digest
    monkeypatch.setattr(catalog, "sources_digest", lambda *given: digested.append(1) or digest(*given))

    assert catalog.read(source, "w1") is first and len(parsed) == once and not digested, (
        "defence_state reads the catalog on every call; parsing its YAML each time took 0.19 s of a 0.19 s read, "
        "and every file read waits for the interpreter lock behind the rounds' background readers")

    monkeypatch.setattr(catalog, "RECHECK_SECONDS", 0)
    assert catalog.read(source, "w1") is first and len(parsed) == once and digested

    rewritten(source, "w1", title="changed")

    assert catalog.read(source, "w1").title == "changed"


def test_the_wargame_steps_are_read_from_its_missions_file(source):
    steps = catalog.read(source, "w1").missions

    assert steps[0] == {"key": "visit", "name": steps[0]["name"], "check": "request /"}
    assert {step["check"].split(" ")[0] for step in steps} == {"request", "command", "loot"}


def test_a_wargame_without_a_missions_file_has_no_steps(source):
    (source / "wargames" / "w2" / "missions.yaml").unlink()

    assert catalog.read(source, "w2").missions == ()


def test_a_broken_step_is_named_with_its_file(source):
    (source / "wargames" / "w2" / "missions.yaml").write_text(
        yaml.safe_dump({"steps": [{"key": "loot", "name": "hand in", "check": "loot"}]}))

    with pytest.raises(catalog.CatalogBroken, match=r"missions.yaml: steps\[0\].check loot_not_taken"):
        catalog.read(source, "w2")


def test_the_example_wargames_name_their_own_target_image_port_80_and_their_starting_ids_rules():
    for wargame in catalog.wargames(REPO):
        assert wargame.target_image and wargame.port == 80 and "alert http" in wargame.ids_rules, wargame.id


def test_a_wargame_reads_its_own_target_image_port_and_starting_ids_rules(source):
    rules = 'alert http any any -> any any (msg:"x"; sid:9100001; rev:1;)\n'
    rewritten(source, "w2", target_image="5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11", port=8443, ids_rules=rules)

    corp = catalog.read(source, "w2")
    assert (corp.target_image, corp.port, corp.ids_rules) == ("5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11", 8443, rules)


@pytest.mark.parametrize("port", [22, 0, 65535])
def test_a_port_outside_the_allow_list_is_refused_by_name(source, port):
    rewritten(source, "w2", port=port)

    with pytest.raises(catalog.CatalogBroken, match=f"port {port} is none of"):
        catalog.read(source, "w2")


@pytest.mark.parametrize("port", ["80", True, 443.0, 80.0])
def test_a_port_that_is_no_whole_number_is_refused_as_the_range_plan_refuses_it(source, port):
    rewritten(source, "w2", port=port)

    with pytest.raises(catalog.CatalogBroken, match=f"port {port!r} is no port number"):
        catalog.read(source, "w2")


def test_a_wargame_may_name_no_app(source):
    path = source / "wargames" / "w2" / "wargame.yaml"
    declared = yaml.safe_load(path.read_text())
    del declared["app"]
    path.write_text(yaml.safe_dump(declared))

    assert catalog.read(source, "w2").app == ""
