import copy

import pytest

from domain.wargames import aimed_at, benign_answered, benign_names, export_errors, round_cases, tried_errors

PORTS = (1, 80, 443)
GONE = object()
SEARCH = {"name": "normal-search", "title": "Search", "correlation": "marker", "timeout": 5, "expected_status": 200, "expected_text": "결과",
          "request": {"method": "GET", "path": "/search/?q=it's!~", "params": {"q": "a"}, "headers": {"X": "1"},
                      "prefetch": {"from": "/", "pattern": 'token="([a-f0-9]+)"'}}}
SQLI = {"name": "sqli-search", "expect": "SQL", "request": {"path": "/search/"}, "objectives": []}
SQLMAP = {"name": "sqlmap-dump", "title": "", "correlation": "window", "tool": "sqlmap", "args": ["-u", "{target}"],
          "objectives": ["some", "all"]}
EXPORT = {
    "wargame": {"name": "Shop", "lead": "", "about": "A shop."},
    "document": {
        "image": "5323c2dc-dae9-4278-8110-af3c6d99d919", "port": 443, "judge_files": ["reset", "check"],
        "ids_rules": '# kept off\n\nalert http any any -> any any (msg:"probe"; content:"x"; sid:9000001; rev:1;)\n',
        "objectives": [
            {"key": "some", "name": "Some accounts", "judge": "values_any", "min_matched": 1},
            {"key": "admin", "name": "Admin account", "judge": "values_account", "account": "admin"},
            {"key": "all", "name": "Every account", "judge": "values_all", "coverage": 1.0},
            {"key": "rogue", "name": "Rogue admin", "judge": "check", "check": "rogue_admin"}],
        "benign_requests": [SEARCH],
        "attack_requests": [SQLI, SQLMAP],
        "missions": [{"key": "visit", "name": "Visit", "check": "request /"}, {"key": "hand-in", "name": "Hand in", "check": "loot"}],
    },
}
DOCUMENT = EXPORT["document"]


def changed(changes, given=EXPORT):
    made = copy.deepcopy(given)
    for path, value in changes.items():
        *way, last = [int(part) if part.isdigit() else part for part in path.split(".")]
        held = made
        for part in way:
            held = held[part]
        if value is GONE:
            del held[last]
        elif isinstance(held, list) and last == len(held):
            held.append(value)
        else:
            held[last] = value
    return made


def shown(errors):
    return [(error.path, error.code, *(dict(error.params),) * bool(error.params)) for error in errors]


NO_REQUESTS = {"document.benign_requests": GONE, "document.attack_requests": GONE, "document.missions": GONE}
OPTIONAL = {"document.port": GONE, "document.ids_rules": GONE, "document.objectives.0.min_matched": GONE, "document.objectives.2.coverage": GONE,
            "document.attack_requests.0.objectives": GONE, "document.attack_requests.1.args": GONE, "wargame.lead": GONE, "wargame.about": GONE,
            "document.benign_requests.0": {"name": "a", "request": {"path": "/"}}}


@pytest.mark.parametrize("changes", [
    {}, NO_REQUESTS, OPTIONAL,
    {"document.port": 80, "document.ids_rules": "", "document.objectives.2.coverage": 0.5, "wargame.name": "S" * 200, "wargame.lead": "L" * 200},
    {"document.benign_requests.0.name": "a" * 80, "document.benign_requests.0.expected_status": 100, "document.attack_requests.0.timeout": 0.5,
     "document.attack_requests.0.expect": "S" * 200, "document.attack_requests.1.tool": "curl"},
    {"document.benign_requests.0.expected_status": 599},
])
def test_a_wargame_within_the_rules_is_accepted(changes):
    assert shown(export_errors(changed(changes), PORTS)) == []


FILES = {"choices": ("reset", "check")}
TOOLS = {"choices": ("curl", "sqlmap")}
AIMS = {"choices": ("admin", "all", "rogue", "some")}
JUDGES = {"choices": ("values_any", "values_account", "values_all", "check")}
OF_AN_ATTACK = {"choices": ("name", "title", "correlation", "request", "timeout", "expect", "tool", "args", "objectives")}
OF_A_BENIGN = {"choices": ("name", "title", "correlation", "request", "timeout", "expected_status", "expected_text")}


@pytest.mark.parametrize("path, value, refused", [
    ("image", " ", [("image", "required")]),
    ("image", GONE, [("image", "required")]),
    ("app", "w1", [("app", "unknown_field", {"choices": (
        "image", "docker", "port", "judge_files", "ids_rules", "objectives", "benign_requests", "attack_requests",
        "missions")})]),
    *(("port", port, [("port", "invalid_choice", {"choices": PORTS})]) for port in (22, True, 80.0, "80")),
    *(("judge_files", wrong, [("judge_files", "required", FILES), ("missions[1].check", "loot_not_taken")]) for wrong in ([], "reset")),
    ("judge_files", ["reset", "reset", "check"], [("judge_files", "duplicate_key")]),
    ("judge_files", ["reset", "verify", "check"], [("judge_files[1]", "invalid_choice", FILES)]),
    ("judge_files", ["reset"], [("objectives[3].judge", "invalid_choice", {"choices": ("values_any", "values_account", "values_all")})]),
    ("judge_files", ["check"], [*((f"objectives[{n}].judge", "invalid_choice", {"choices": ("check",)}) for n in range(3)),
                                ("missions[1].check", "loot_not_taken")]),
    ("ids_rules", 3, [("ids_rules", "not_a_text")]),
    ("ids_rules", "# off\nblock everything\n", [("ids_rules", "ids_rule_form", {"line": 2})]),
    ("missions.0.check", "ping", [("missions[0].check", "not_a_check", {"choices": ("request", "command", "loot")})]),
    ("objectives.4", "loot", [("objectives[4]", "not_an_object")]),
    ("objectives.4", {"key": "rogue", "name": "Again", "judge": "check", "check": "rogue_admin"},
     [("objectives[4].key", "duplicate_key"), ("objectives[4].check", "duplicate_key")]),
    ("objectives.3.key", "Rogue Admin", [("objectives[3].key", "not_a_key")]),
    ("objectives.3.key", 5, [("objectives[3].key", "not_a_key")]),
    ("objectives.0.name", "", [("objectives[0].name", "required")]),
    ("objectives.0.points", 5, [("objectives[0].points", "unknown_field", {"choices": (
        "key", "name", "judge", "min_matched", "account", "coverage", "check")})]),
    ("objectives.0.judge", "guess", [("objectives[0].judge", "invalid_choice", JUDGES)]),
    ("objectives.1.coverage", 0.5, [("objectives[1].coverage", "unknown_field")]),
    ("objectives.1.account", GONE, [("objectives[1].account", "required")]),
    ("objectives.3.check", " ", [("objectives[3].check", "required")]),
    *(("objectives.0.min_matched", wrong, [("objectives[0].min_matched", "not_a_positive_integer")]) for wrong in (0, True, 1.5)),
    *(("objectives.2.coverage", wrong, [("objectives[2].coverage", "not_a_share")]) for wrong in ("1", True, 0, 1.5)),
    ("benign_requests", {}, [("benign_requests", "not_a_list")]),
    ("benign_requests.1", "GET /", [("benign_requests[1]", "not_an_object")]),
    ("benign_requests.1", SEARCH, [("benign_requests[1].name", "duplicate_key")]),
    ("attack_requests.0.name", "normal-search", [("attack_requests[0].name", "duplicate_key")]),
    *(("attack_requests.0.name", wrong, [("attack_requests[0].name", "not_a_key")]) for wrong in (5, "Search", "a_b", "-a", "a" * 81)),
    ("benign_requests.0.tool", "curl", [("benign_requests[0].tool", "unknown_field", OF_A_BENIGN)]),
    ("attack_requests.0.expected_status", 200, [("attack_requests[0].expected_status", "unknown_field", OF_AN_ATTACK)]),
    ("benign_requests.0.title", 3, [("benign_requests[0].title", "not_a_text")]),
    ("benign_requests.0.correlation", "time", [("benign_requests[0].correlation", "invalid_choice", {"choices": ("marker", "window")})]),
    *(("attack_requests.1.timeout", wrong, [("attack_requests[1].timeout", "min_value")]) for wrong in (0, -1, True, "60")),
    *(("benign_requests.0.expected_status", wrong, [("benign_requests[0].expected_status", *said)]) for wrong, said in (
        (99, ("min_value", {"min": 100})), (600, ("max_value", {"max": 599})), ("200", ("invalid",)), (True, ("invalid",)))),
    ("benign_requests.0.expected_text", "", [("benign_requests[0].expected_text", "blank")]),
    ("benign_requests.0.expected_text", 3, [("benign_requests[0].expected_text", "not_a_text")]),
    ("benign_requests.0.request", GONE, [("benign_requests[0].request", "required")]),
    ("benign_requests.0.request", "/", [("benign_requests[0].request", "not_an_object")]),
    ("benign_requests.0.request.verb", "GET", [("benign_requests[0].request.verb", "unknown_field", {"choices": (
        "method", "path", "params", "data", "json", "headers", "prefetch")})]),
    ("benign_requests.0.request.method", "BREW", [("benign_requests[0].request.method", "invalid_choice", {"choices": (
        "GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")})]),
    ("benign_requests.0.request.path", GONE, [("benign_requests[0].request.path", "required")]),
    *(("benign_requests.0.request.path", wrong, [("benign_requests[0].request.path", "not_a_path")]) for wrong in ("a", "/a b", "/a\tb", 5)),
    *((f"attack_requests.0.request.{name}", "a=1", [(f"attack_requests[0].request.{name}", "not_an_object")])
      for name in ("params", "data", "headers", "prefetch")),
    ("benign_requests.0.request.prefetch.into", "a", [("benign_requests[0].request.prefetch.into", "unknown_field", {"choices": (
        "from", "pattern")})]),
    ("benign_requests.0.request.prefetch.from", GONE, [("benign_requests[0].request.prefetch.from", "required")]),
    ("benign_requests.0.request.prefetch.pattern", GONE, [("benign_requests[0].request.prefetch.pattern", "required")]),
    *(("benign_requests.0.request.prefetch.pattern", wrong, [("benign_requests[0].request.prefetch.pattern", "not_a_pattern")])
      for wrong in ("no group", "(unclosed", 5)),
    ("attack_requests.0.tool", "sqlmap", [("attack_requests[0]", "invalid", {"needs": ("request", "tool")})]),
    ("attack_requests.0.request", GONE, [("attack_requests[0]", "invalid", {"needs": ("request", "tool")})]),
    ("attack_requests.0.args", [], [("attack_requests[0].args", "unknown_field")]),
    ("attack_requests.0.expect", " \n", [("attack_requests[0].expect", "required")]),
    ("attack_requests.0.expect", "S" * 201, [("attack_requests[0].expect", "max_length", {"max": 200})]),
    *(("attack_requests.1.tool", tool, [("attack_requests[1].tool", "invalid_choice", TOOLS)]) for tool in ("nikto", "bash")),
    ("attack_requests.1.tool", "t" * 33, [("attack_requests[1].tool", "max_length", {"max": 32})]),
    ("attack_requests.1.tool", "", [("attack_requests[1].tool", "required")]),
    *(("attack_requests.1.args", wrong, [("attack_requests[1].args", "not_a_list")]) for wrong in ("-u x", ["-u", 1])),
    ("attack_requests.1.objectives", "some", [("attack_requests[1].objectives", "not_a_list")]),
    ("attack_requests.1.objectives", ["some", "gone"], [("attack_requests[1].objectives[1]", "invalid_choice", AIMS)]),
    ("attack_requests.1.objectives", ["some", "some"], [("attack_requests[1].objectives", "duplicate_key")]),
])
def test_a_wrong_value_in_a_document_is_refused_at_its_own_path_with_what_is_allowed(path, value, refused):
    found = shown(export_errors(changed({f"document.{path}": value}), PORTS))

    assert found == [(f"document.{at}", *said) for at, *said in refused]


@pytest.mark.parametrize("given, refused", [
    ([], [("", "not_an_object")]),
    ({"id": "w1"}, [("wargame", "required"), ("document", "required"), ("id", "unknown_field", {"choices": ("wargame", "document")})]),
    ({"wargame": "Shop", "document": "w1"}, [("wargame", "not_an_object"), ("document", "not_an_object")]),
    ({**EXPORT, "wargame": {"lead": 3, "app": "x"}}, [("wargame.app", "unknown_field", {"choices": ("name", "lead", "about")}),
                                                      ("wargame.name", "required"), ("wargame.lead", "not_a_text")]),
    ({**EXPORT, "wargame": {"name": 3, "about": 3}}, [("wargame.name", "not_a_text"), ("wargame.about", "not_a_text")]),
    ({**EXPORT, "wargame": {"name": "S" * 201, "lead": "L" * 201}}, [
        ("wargame.name", "max_length", {"max": 200}), ("wargame.lead", "max_length", {"max": 200})]),
    (changed({**NO_REQUESTS, "document.objectives": []}), [("document.objectives", "required")]),
    (changed({**NO_REQUESTS, "document.objectives": "loot"}), [("document.objectives", "not_a_list")]),
])
def test_an_export_holds_a_named_wargame_and_a_document_with_objectives(given, refused):
    assert shown(export_errors(given, PORTS)) == refused


@pytest.mark.parametrize("kind, entry, refused", [
    ("benign", {"request": {"path": "/"}}, []),
    ("attack", SQLMAP, []),
    ("attack", {**SQLMAP, "objectives": ["gone"]}, [("entry.objectives[0]", "invalid_choice", AIMS)]),
    ("benign", {**SEARCH, "expect": "SQL"}, [("entry.expect", "unknown_field", OF_A_BENIGN)]),
    ("benign", "GET /", [("entry", "not_an_object")]),
    ("probe", SEARCH, [("kind", "invalid_choice", {"choices": ("benign", "attack")})]),
])
def test_a_request_tried_before_it_is_saved_is_checked_as_one_of_its_kind(kind, entry, refused):
    assert shown(tried_errors(kind, entry, DOCUMENT)) == refused


@pytest.mark.parametrize("wanted, status, text, passes", [
    ({}, 399, "", True), ({}, 400, "", False), ({}, 0, "", False),
    ({"expected_status": 404}, 404, "", True), ({"expected_status": 302}, 200, "", False),
    ({"expected_text": "로그인"}, 200, "<a>로그인</a>", True), ({"expected_text": "로그인"}, 200, "<a>login</a>", False),
    ({"expected_text": "ok"}, 500, "ok", False),
])
def test_a_customer_was_answered_when_the_status_and_the_text_are_the_ones_expected_or_the_status_is_below_400(wanted, status, text, passes):
    assert benign_answered(wanted, status, text) is passes


def test_a_document_gives_its_attack_and_benign_cases_and_the_attacks_aimed_at_each_objective():
    bare = changed({name.removeprefix("document."): GONE for name in NO_REQUESTS}, DOCUMENT)

    assert round_cases(DOCUMENT) == [{**{key: value for key, value in one.items() if key != "objectives"}, "malicious": True}
                                     for one in (SQLI, SQLMAP)] + [{**SEARCH, "malicious": False}]
    assert (round_cases(bare), benign_names(DOCUMENT), benign_names(bare)) == ([], ("normal-search",), ())
    assert aimed_at(DOCUMENT) == {"some": ("sqlmap-dump",), "admin": (), "all": ("sqlmap-dump",), "rogue": ()}
    assert aimed_at(bare) == dict.fromkeys(("some", "admin", "all", "rogue"), ())


FROM_DOCKER = {"wargame.lead": "A shop on Flask.", "document.docker": "dokuwiki/dokuwiki:stable", "document.port": GONE}


@pytest.mark.parametrize("docker", ["nginx", "dokuwiki/dokuwiki:stable", "ghcr.io:443/a/b@sha256:0a1b"])
def test_a_document_that_names_a_docker_image_needs_no_openstack_image(docker):
    given = changed({**FROM_DOCKER, "document.image": GONE, "document.docker": docker})

    assert shown(export_errors(given, PORTS)) == []


def test_a_document_that_names_a_docker_image_is_served_on_80_alone():
    assert shown(export_errors(changed({**FROM_DOCKER, "document.port": 80}), PORTS)) == []
    assert shown(export_errors(changed({**FROM_DOCKER, "document.port": 443}), PORTS)) == [
        ("document.port", "invalid_choice", {"choices": (80,)})]


@pytest.mark.parametrize("docker", [None, "", 5, "A/b", "a b", "a'b", "a;b", "a$(b)", "a\nb", "-a", "a" * 201])
def test_a_docker_image_name_that_is_not_plain_is_refused(docker):
    assert shown(export_errors(changed({**FROM_DOCKER, "document.docker": docker}), PORTS)) == [
        ("document.docker", "not_a_docker_image")]


@pytest.mark.parametrize("path, value, code", [
    ("wargame.name", "a · b", "text_middle_dot"), ("wargame.lead", " ", "required"), ("wargame.about", GONE, "required"),
    ("wargame.lead", "L" * 61, "text_too_long"), ("wargame.about", "A" * 501, "text_too_long")])
def test_a_docker_wargame_s_texts_are_held_to_what_a_problem_takes_and_no_other_wargame_s_are(path, value, code):
    refused = shown(export_errors(changed({**FROM_DOCKER, path: value}), PORTS))

    assert [found[:2] for found in refused] == [(path, code)]
    assert shown(export_errors(changed({path: value}), PORTS)) == []
