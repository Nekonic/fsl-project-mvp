import copy

import pytest

from domain.wargames import (
    DOCUMENT_KEYS,
    EXPECT_MAX,
    STATUS_HIGHEST,
    STATUS_LOWEST,
    TOOL_MAX,
    WARGAME_LEAD_MAX,
    WARGAME_NAME_MAX,
    aimed_at,
    benign_answered,
    benign_names,
    document_errors,
    tried_errors,
    export_errors,
    round_cases,
    wargame_errors,
)

PORTS = (80, 443, 8080)

DOCUMENT = {
    "image": "5323c2dc-dae9-4278-8110-af3c6d99d919",
    "port": 80,
    "judge_files": ["reset", "check"],
    "ids_rules": 'alert http any any -> any any (msg:"probe"; content:"x"; sid:9000001; rev:1;)\n',
    "objectives": [
        {"key": "some", "name": "Some accounts", "judge": "values_any", "min_matched": 1},
        {"key": "admin", "name": "Admin account", "judge": "values_account", "account": "admin"},
        {"key": "all", "name": "Every account", "judge": "values_all", "coverage": 1.0},
        {"key": "rogue", "name": "Rogue admin", "judge": "check", "check": "rogue_admin"},
    ],
    "benign_requests": [
        {"name": "normal-search", "title": "Search", "correlation": "marker",
         "request": {"method": "GET", "path": "/search/", "params": {"q": "it's"}}},
    ],
    "attack_requests": [
        {"name": "sqli-search", "title": "Search injection", "expect": "SQL", "correlation": "marker",
         "request": {"method": "GET", "path": "/search/", "params": {"q": "' OR 1=1--"}}, "objectives": []},
        {"name": "sqlmap-dump", "title": "sqlmap dump", "expect": "SQL", "correlation": "marker",
         "tool": "sqlmap", "args": ["-u", "{target}/?sort=id*"], "objectives": ["some", "admin", "all"]},
        {"name": "rogue", "title": "Rogue admin", "correlation": "marker", "timeout": 60,
         "request": {"method": "POST", "path": "/wp-login.php", "data": {"user": "x"}}, "objectives": ["rogue"]},
    ],
    "missions": [{"key": "visit", "name": "Visit", "check": "request /"}],
}


def codes(doc, ports=PORTS):
    return [(error.path, error.code) for error in document_errors(doc, ports)]


def changed(edit):
    doc = copy.deepcopy(DOCUMENT)
    edit(doc)
    return doc


def test_a_whole_document_has_no_errors():
    assert codes(DOCUMENT) == []


def test_the_document_names_its_keys_and_refuses_others():
    assert set(DOCUMENT) == set(DOCUMENT_KEYS)
    assert ("app", "unknown_field") in codes(changed(lambda doc: doc.update(app="w1")))
    assert codes("w1") == [("", "not_an_object")]


def test_the_image_is_required():
    assert codes(changed(lambda doc: doc.update(image=" "))) == [("image", "required")]
    assert codes(changed(lambda doc: doc.pop("image"))) == [("image", "required")]


def test_the_port_comes_from_the_allow_list_and_defaults_to_80():
    assert codes(changed(lambda doc: doc.update(port=22))) == [("port", "invalid_choice")]
    assert codes(changed(lambda doc: doc.update(port=True))) == [("port", "invalid_choice")]
    assert codes(changed(lambda doc: doc.pop("port"))) == []


def test_judge_files_name_reset_check_or_both_once():
    assert codes(changed(lambda doc: doc.update(judge_files=[]))) == [("judge_files", "required")]
    assert codes(changed(lambda doc: doc.update(judge_files=["reset", "reset", "check"]))) == [
        ("judge_files", "duplicate_key")]
    assert codes(changed(lambda doc: doc.update(judge_files=["reset", "verify", "check"]))) == [
        ("judge_files[1]", "invalid_choice")]


def test_each_objective_names_a_judge_whose_file_the_target_has():
    doc = changed(lambda doc: doc.update(judge_files=["reset"]))
    assert codes(doc) == [("objectives[3].judge", "invalid_choice")]
    assert codes(changed(lambda doc: doc["objectives"][0].update(judge="guess"))) == [
        ("objectives[0].judge", "invalid_choice")]


def test_each_judge_reads_only_its_own_parameter():
    assert codes(changed(lambda doc: doc["objectives"][1].update(coverage=0.5))) == [
        ("objectives[1].coverage", "unknown_field")]
    assert codes(changed(lambda doc: doc["objectives"][1].pop("account"))) == [("objectives[1].account", "required")]
    assert codes(changed(lambda doc: doc["objectives"][0].update(min_matched=0))) == [
        ("objectives[0].min_matched", "min_value")]
    assert codes(changed(lambda doc: doc["objectives"][2].update(coverage=1.5))) == [
        ("objectives[2].coverage", "max_value")]
    assert codes(changed(lambda doc: doc["objectives"][3].update(check=""))) == [("objectives[3].check", "required")]


def test_objective_keys_and_check_names_are_unique_and_named():
    def twice(doc):
        doc["objectives"].append(dict(doc["objectives"][3], key="rogue"))

    assert codes(changed(twice)) == [("objectives[4].key", "duplicate_key"), ("objectives[4].check", "duplicate_key")]
    assert codes(changed(lambda doc: doc["objectives"][0].update(name=""))) == [("objectives[0].name", "required")]
    assert codes(changed(lambda doc: doc["objectives"][0].update(key="Some Accounts"))) == [
        ("objectives[0].key", "not_a_key"), ("attack_requests[1].objectives[0]", "invalid_choice")]


def test_a_wargame_has_at_least_one_objective():
    assert codes(changed(lambda doc: doc.update(objectives=[], attack_requests=[]))) == [("objectives", "required")]


def test_benign_requests_are_http_requests_with_unique_names():
    assert codes(changed(lambda doc: doc["benign_requests"][0].update(tool="curl"))) == [
        ("benign_requests[0].tool", "unknown_field")]
    assert codes(changed(lambda doc: doc["benign_requests"][0]["request"].pop("path"))) == [
        ("benign_requests[0].request.path", "required")]
    assert codes(changed(lambda doc: doc["benign_requests"][0]["request"].update(path="search"))) == [
        ("benign_requests[0].request.path", "invalid")]
    assert codes(changed(lambda doc: doc["benign_requests"][0]["request"].update(method="BREW"))) == [
        ("benign_requests[0].request.method", "invalid_choice")]
    assert codes(changed(lambda doc: doc["benign_requests"].append(dict(doc["benign_requests"][0])))) == [
        ("benign_requests[1].name", "duplicate_key")]


def test_a_prefetch_names_the_page_it_reads_and_a_pattern_with_a_group_to_take():
    def prefetching(spec):
        return codes(changed(lambda doc: doc["benign_requests"][0]["request"].update(prefetch=spec)))

    at = "benign_requests[0].request.prefetch"
    good = {"from": "/accounts/login/", "pattern": 'value="([a-f0-9]+)"'}
    assert prefetching(good) == []
    assert prefetching({**good, "pattern": "csrftoken=(?P<cookie>[A-Za-z0-9]+)"}) == []
    assert prefetching({"from": "/accounts/login/"}) == [(f"{at}.pattern", "required")]
    assert prefetching({"pattern": good["pattern"]}) == [(f"{at}.from", "required")]
    assert prefetching({**good, "from": "accounts/login/"}) == [(f"{at}.from", "invalid")]
    assert prefetching({**good, "from": "/a b"}) == [(f"{at}.from", "invalid")]
    assert prefetching({**good, "from": 5}) == [(f"{at}.from", "invalid")]
    assert prefetching({**good, "pattern": "csrftoken=[A-Za-z0-9]+"}) == [(f"{at}.pattern", "invalid")]
    assert prefetching({**good, "pattern": "(unclosed"}) == [(f"{at}.pattern", "invalid")]
    assert prefetching({**good, "pattern": 5}) == [(f"{at}.pattern", "invalid")]
    assert prefetching({**good, "into": "token"}) == [(f"{at}.into", "unknown_field")]
    assert prefetching("/accounts/login/") == [(at, "not_an_object")]


def test_a_benign_request_may_name_the_status_and_text_its_answer_holds():
    def expecting(**given):
        return changed(lambda doc: doc["benign_requests"][0].update(given))

    assert codes(expecting(expected_status=200, expected_text="검색 결과")) == []
    assert codes(expecting(expected_status=99)) == [("benign_requests[0].expected_status", "min_value")]
    assert codes(expecting(expected_status=600)) == [("benign_requests[0].expected_status", "max_value")]
    assert codes(expecting(expected_status="200")) == [("benign_requests[0].expected_status", "invalid")]
    assert codes(expecting(expected_status=True)) == [("benign_requests[0].expected_status", "invalid")]
    assert codes(expecting(expected_text="")) == [("benign_requests[0].expected_text", "blank")]
    assert codes(expecting(expected_text=3)) == [("benign_requests[0].expected_text", "not_a_text")]
    assert codes(changed(lambda doc: doc["attack_requests"][0].update(expected_status=200))) == [
        ("attack_requests[0].expected_status", "unknown_field")]


def test_a_benign_answer_passes_by_its_expected_status_and_text_or_below_400_when_none_is_named():
    plain = {"name": "home", "request": {"path": "/"}}
    named = {**plain, "expected_status": 302, "expected_text": "로그인"}

    assert benign_answered(plain, 200, "") and benign_answered(plain, 399, "")
    assert not benign_answered(plain, 400, "") and not benign_answered(plain, 0, "")
    assert benign_answered(named, 302, "<a>로그인</a>")
    assert not benign_answered(named, 200, "<a>로그인</a>") and not benign_answered(named, 302, "<a>login</a>")
    assert benign_answered({**plain, "expected_status": 404}, 404, "")
    assert benign_answered({**plain, "expected_text": "ok"}, 201, "all ok") and not benign_answered(
        {**plain, "expected_text": "ok"}, 500, "ok")


def test_a_tried_entry_is_checked_as_one_request_of_its_kind_against_the_document_s_objectives():
    benign = DOCUMENT["benign_requests"][0]
    attack = DOCUMENT["attack_requests"][1]

    assert tried_errors("benign", benign, DOCUMENT) == []
    assert tried_errors("attack", attack, DOCUMENT) == []
    assert tried_errors("attack", {k: v for k, v in attack.items() if k != "name"}, DOCUMENT) == []
    assert [(e.path, e.code) for e in tried_errors("benign", attack, DOCUMENT)] == [
        ("entry.expect", "unknown_field"), ("entry.tool", "unknown_field"), ("entry.args", "unknown_field"),
        ("entry.objectives", "unknown_field"), ("entry.request", "required")]
    assert [(e.path, e.code) for e in tried_errors("attack", {**attack, "objectives": ["gone"]}, DOCUMENT)] == [
        ("entry.objectives[0]", "invalid_choice")]
    assert [(e.path, e.code) for e in tried_errors("probe", benign, DOCUMENT)] == [("kind", "invalid_choice")]
    assert [(e.path, e.code) for e in tried_errors("benign", "GET /", DOCUMENT)] == [("entry", "not_an_object")]


def test_a_wargame_may_list_no_benign_requests():
    assert codes(changed(lambda doc: doc.update(benign_requests=[]))) == []


def test_attack_requests_send_a_request_or_run_a_tool_and_aim_at_known_objectives():
    assert codes(changed(lambda doc: doc["attack_requests"][0].update(tool="sqlmap", args=[]))) == [
        ("attack_requests[0]", "invalid")]
    assert codes(changed(lambda doc: doc["attack_requests"][1].update(args="-u x"))) == [
        ("attack_requests[1].args", "not_a_list")]
    assert codes(changed(lambda doc: doc["attack_requests"][2].update(objectives=["gone"]))) == [
        ("attack_requests[2].objectives[0]", "invalid_choice")]
    assert codes(changed(lambda doc: doc["attack_requests"][0].update(name="normal-search"))) == [
        ("attack_requests[0].name", "duplicate_key")]
    for blank in ("", " ", "\t", " \n "):
        assert codes(changed(lambda doc: doc["attack_requests"][0].update(expect=blank))) == [
            ("attack_requests[0].expect", "required")]


def test_an_attack_request_s_expect_and_tool_fit_what_an_action_keeps():
    def attack(index, **given):
        return [(error.path, error.code, error.params) for error in document_errors(
            changed(lambda doc: doc["attack_requests"][index].update(given)), PORTS)]

    assert attack(0, expect="S" * EXPECT_MAX) == []
    assert attack(0, expect="S" * (EXPECT_MAX + 1)) == [
        ("attack_requests[0].expect", "max_length", (("max", EXPECT_MAX),))]
    assert attack(1, tool="curl") == []
    assert attack(1, tool="t" * (TOOL_MAX + 1)) == [("attack_requests[1].tool", "max_length", (("max", TOOL_MAX),))]


@pytest.mark.parametrize("tool", ["nikto", "nmap", "wpscan", "bash"])
def test_an_attack_request_runs_only_a_tool_the_platform_can_mark(tool):
    refused = [(error.path, error.code, error.params) for error in document_errors(
        changed(lambda doc: doc["attack_requests"][1].update(tool=tool)), PORTS)]

    assert refused == [("attack_requests[1].tool", "invalid_choice", (("choices", ("curl", "sqlmap")),))]


def test_starting_ids_rules_may_be_empty_and_otherwise_are_rules():
    assert codes(changed(lambda doc: doc.update(ids_rules=""))) == []
    assert codes(changed(lambda doc: doc.pop("ids_rules"))) == []
    assert codes(changed(lambda doc: doc.update(ids_rules="# kept off\n\nalert tcp any any -> any any (sid:1;)\n"))) == []
    assert codes(changed(lambda doc: doc.update(ids_rules="block everything\n"))) == [("ids_rules", "ids_rule_form")]
    assert codes(changed(lambda doc: doc.update(ids_rules=3))) == [("ids_rules", "not_a_text")]


def test_mission_steps_follow_the_mission_rules():
    assert codes(changed(lambda doc: doc.update(missions=[{"key": "x", "name": "x", "check": "ping"}]))) == [
        ("missions[0].check", "not_a_check")]
    assert codes(changed(lambda doc: doc.update(judge_files=["check"], objectives=[DOCUMENT["objectives"][3]],
                                                 attack_requests=[DOCUMENT["attack_requests"][2]],
                                                 missions=[{"key": "x", "name": "x", "check": "loot"}]))) == [
        ("missions[0].check", "loot_not_taken")]


def test_the_wargame_part_needs_a_name_and_takes_an_optional_lead_and_about():
    assert [(error.path, error.code) for error in wargame_errors({"name": "Shop"})] == []
    assert [(error.path, error.code) for error in wargame_errors({"name": " ", "lead": 3})] == [
        ("wargame.name", "required"), ("wargame.lead", "not_a_text")]
    assert [(error.path, error.code) for error in wargame_errors({"name": "Shop", "app": "x"})] == [
        ("wargame.app", "unknown_field")]


def test_the_wargame_name_and_lead_fit_what_a_wargame_keeps():
    def named(**given):
        return [(error.path, error.code, error.params) for error in wargame_errors({"name": "Shop", **given})]

    assert named(name="S" * WARGAME_NAME_MAX, lead="L" * WARGAME_LEAD_MAX) == []
    assert named(name="S" * (WARGAME_NAME_MAX + 1)) == [("wargame.name", "max_length", (("max", WARGAME_NAME_MAX),))]
    assert named(lead="L" * (WARGAME_LEAD_MAX + 1)) == [("wargame.lead", "max_length", (("max", WARGAME_LEAD_MAX),))]


def test_an_export_holds_the_wargame_part_and_the_document():
    assert [(error.path, error.code) for error in export_errors(
        {"wargame": {"name": "Shop"}, "document": DOCUMENT}, PORTS)] == []
    assert [(error.path, error.code) for error in export_errors(
        {"wargame": {"name": "Shop"}, "document": changed(lambda doc: doc.update(port=22))}, PORTS)] == [
        ("document.port", "invalid_choice")]
    assert [(error.path, error.code) for error in export_errors({"document": DOCUMENT, "id": "w1"}, PORTS)] == [
        ("wargame", "required"), ("id", "unknown_field")]


def test_a_round_fires_attack_requests_as_malicious_cases_and_benign_requests_as_benign_ones():
    cases = round_cases(DOCUMENT)

    assert [(case["name"], case["malicious"]) for case in cases] == [
        ("sqli-search", True), ("sqlmap-dump", True), ("rogue", True), ("normal-search", False)]
    assert "objectives" not in cases[1] and cases[1]["tool"] == "sqlmap"
    assert benign_names(DOCUMENT) == ("normal-search",)


def test_an_objective_holds_the_attack_requests_aimed_at_it():
    assert aimed_at(DOCUMENT) == {"some": ("sqlmap-dump",), "admin": ("sqlmap-dump",), "all": ("sqlmap-dump",),
                                  "rogue": ("rogue",)}


def objective(index, **given):
    return lambda doc: doc["objectives"][index].update(given)


def attack(index, **given):
    return lambda doc: doc["attack_requests"][index].update(given)


def sent(**given):
    return lambda doc: doc["benign_requests"][0]["request"].update(given)


def popped(where, name):
    return lambda doc: where(doc).pop(name)


@pytest.mark.parametrize("edit, refused", [
    (objective(2, coverage="abc"), [("objectives[2].coverage", "invalid")]),
    (objective(2, coverage=True), [("objectives[2].coverage", "invalid")]),
    (objective(2, coverage=0), [("objectives[2].coverage", "min_value")]),
    (objective(2, coverage=-1), [("objectives[2].coverage", "min_value")]),
    (objective(0, min_matched=True), [("objectives[0].min_matched", "min_value")]),
    (objective(0, min_matched=1.5), [("objectives[0].min_matched", "min_value")]),
    (objective(0, key=5), [("objectives[0].key", "not_a_key"), ("attack_requests[1].objectives[0]", "invalid_choice")]),
    (lambda doc: doc["objectives"].append("loot"), [("objectives[4]", "not_an_object")]),
    (lambda doc: doc.update(objectives="loot", attack_requests=[]), [("objectives", "not_a_list")]),
    (lambda doc: doc.update(judge_files="reset"), [("judge_files", "required")]),
    (lambda doc: doc.update(judge_files=["verify", "verify"]), [
        ("judge_files[0]", "invalid_choice"), ("judge_files[1]", "invalid_choice")]),
    (lambda doc: doc.update(port=80.0), [("port", "invalid_choice")]),
    (attack(2, timeout=True), [("attack_requests[2].timeout", "min_value")]),
    (attack(2, timeout=0), [("attack_requests[2].timeout", "min_value")]),
    (attack(2, timeout=-1), [("attack_requests[2].timeout", "min_value")]),
    (attack(2, timeout="60"), [("attack_requests[2].timeout", "min_value")]),
    (attack(0, name=5), [("attack_requests[0].name", "not_a_key")]),
    (attack(0, name="Search Injection"), [("attack_requests[0].name", "not_a_key")]),
    (attack(0, name="login.sqli"), [("attack_requests[0].name", "not_a_key")]),
    (attack(0, name="login_sqli"), [("attack_requests[0].name", "not_a_key")]),
    (attack(0, name="-login"), [("attack_requests[0].name", "not_a_key")]),
    (attack(0, name="a" * 81), [("attack_requests[0].name", "not_a_key")]),
    (attack(1, args=["a", 1]), [("attack_requests[1].args", "not_a_list")]),
    (attack(1, tool=""), [("attack_requests[1].tool", "required")]),
    (attack(1, objectives="some"), [("attack_requests[1].objectives", "not_a_list")]),
    (sent(path="/search/ x"), [("benign_requests[0].request.path", "invalid")]),
    (sent(path="/search/\tx"), [("benign_requests[0].request.path", "invalid")]),
    (sent(path="/search/\x01"), [("benign_requests[0].request.path", "invalid")]),
    (lambda doc: doc["benign_requests"][0].update(title=3), [("benign_requests[0].title", "not_a_text")]),
])
def test_a_wrong_value_is_refused_at_its_own_path_with_its_own_code(edit, refused):
    assert codes(changed(edit)) == refused


@pytest.mark.parametrize("edit", [
    objective(2, coverage=0.5),
    popped(lambda doc: doc["objectives"][2], "coverage"),
    popped(lambda doc: doc["objectives"][0], "min_matched"),
    attack(2, timeout=0.5),
    sent(path="/search/?q=it's!~"),
    lambda doc: doc["benign_requests"][0].update(expected_status=STATUS_LOWEST),
    lambda doc: doc["benign_requests"][0].update(expected_status=STATUS_HIGHEST),
    lambda doc: doc["benign_requests"][0].update(title=""),
    popped(lambda doc: doc["attack_requests"][0], "objectives"),
    attack(0, name="login-sqli-2"),
    attack(0, name="a" * 80),
])
def test_a_value_inside_what_the_document_allows_is_accepted(edit):
    assert codes(changed(edit)) == []


def test_a_wrong_text_is_named_as_not_a_text_even_where_it_is_required():
    assert [(error.path, error.code) for error in wargame_errors({"name": 3, "lead": ""})] == [
        ("wargame.name", "not_a_text")]


def test_a_port_must_be_a_whole_number_not_a_boolean_that_equals_one():
    assert codes(changed(lambda doc: doc.update(port=True)), ports=(1, 80)) == [("port", "invalid_choice")]


def test_refusals_name_the_bounds_and_choices_they_hold_to():
    def shown(edit):
        return [(error.path, error.code, error.params) for error in document_errors(changed(edit), PORTS)]

    assert shown(objective(0, min_matched=0)) == [("objectives[0].min_matched", "min_value", (("min", 1),))]
    assert shown(objective(2, coverage=1.5)) == [("objectives[2].coverage", "max_value", (("max", 1),))]
    assert shown(lambda doc: doc.update(judge_files=["reset"])) == [
        ("objectives[3].judge", "invalid_choice", (("choices", ("values_any", "values_account", "values_all")),))]
    assert shown(lambda doc: doc.update(ids_rules="alert tcp any any -> any any (sid:1;)\nblock all\n")) == [
        ("ids_rules", "ids_rule_form", (("line", 2),))]


def test_a_document_without_requests_or_aims_fires_and_aims_nothing():
    bare = {key: value for key, value in DOCUMENT.items() if key not in ("attack_requests", "benign_requests")}
    unaimed = changed(popped(lambda doc: doc["attack_requests"][1], "objectives"))

    assert codes(bare) == []
    assert round_cases(bare) == [] and benign_names(bare) == ()
    assert aimed_at(bare) == {"some": (), "admin": (), "all": (), "rogue": ()}
    assert aimed_at(unaimed) == {"some": (), "admin": (), "all": (), "rogue": ("rogue",)}
