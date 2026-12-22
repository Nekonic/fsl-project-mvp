import pytest

from domain.missions import (
    Missions,
    ObjectiveMark,
    Trail,
    lines,
    own_steps,
    programs_in,
    step_errors,
    steps_done,
    steps_of,
)

STEPS = [{"key": "visit", "name": "Visit the site", "check": "request /"},
         {"key": "search", "name": "Ask the search page", "check": "request /search/"},
         {"key": "scan", "name": "Scan with nmap", "check": "command nmap"},
         {"key": "sqlmap", "name": "Run sqlmap", "check": "command sqlmap"},
         {"key": "loot", "name": "Hand in loot", "check": "loot"}]


@pytest.mark.parametrize("trail, done", [
    (Trail(), set()),
    (Trail(paths=("/search/?q=x",)), {"visit", "search"}),
    (Trail(paths=("/?next=/search/",)), {"visit"}),
    (Trail(commands=("echo hi", "sudo nmap -sV target")), {"scan"}),
    (Trail(commands=("echo nmap",)), set()),
    (Trail(tools=("sqlmap",)), {"sqlmap"}),
    (Trail(loot_sent=True), {"loot"}),
])
def test_a_step_is_done_by_the_request_the_command_or_the_loot_it_checks(trail, done):
    assert step_errors(STEPS, "missions", takes_loot=True) == []
    assert steps_done(steps_of(STEPS), trail) == done


def test_a_stored_step_that_breaks_the_form_is_left_out():
    assert steps_of(["visit", {**STEPS[0], "check": "look"}, {**STEPS[0], "key": 5}, {**STEPS[0], "name": None}, STEPS[1]]) == steps_of(STEPS[1:2])
    assert steps_of(None) == ()


@pytest.mark.parametrize("line, programs", [
    ("HOSTS=a:b /usr/bin/sqlmap -u x | tee out", {"sqlmap", "tee"}),
    ("echo nmap; curl -s x && whatweb -h", {"echo", "curl", "whatweb"}),
    ("echo 'unterminated", {"echo"}),
    ("sudo -u root sqlmap -u https://target/ --batch", {"sqlmap"}),
    ("sudo -E nmap target", {"nmap"}),
    ("timeout -s KILL 10 curl x", {"curl"}),
    ("nmap 10; 7z x", {"nmap", "7z"}),
    ("for i in 1 2 3; do curl x; done", {"curl"}),
    ("if ! nmap target; then { curl x; } fi; (id) & exit || ls", {"nmap", "curl", "id", "exit", "ls"}),
    ("cat urls.txt | xargs -I{} sqlmap -u {} --batch", {"cat", "sqlmap"}),
    ("watch -n 30 nmap -sV 10.0.0.1", {"nmap"}),
    ("watch 'nmap -sV 10.0.0.1'", {"nmap"}),
    ("sh -c 'sudo nmap target; curl x'", {"sh", "nmap", "curl"}),
    ("/bin/bash -lc 'nmap target' curl", {"bash", "nmap"}),
    ("bash script.sh; echo -c nmap", {"bash", "echo"}),
])
def test_a_command_line_names_the_programs_it_runs_and_not_their_arguments(line, programs):
    assert programs_in(line) == programs


@pytest.mark.parametrize("matchup, own, shown", [
    ("sandbox", None, True), ("sandbox", [], True), ("pvp", None, False), ("pvp", [], False), ("def_vs_bot", None, False),
    ("atk_vs_bot", None, False), ("", None, False), ("pvp", STEPS, True), ("atk_vs_bot", STEPS, True),
])
def test_a_wargame_s_steps_show_in_a_sandbox_round_only_and_a_problem_s_own_in_every_round(matchup, own, shown):
    missions = Missions(steps_of(STEPS[:2]), (ObjectiveMark("some", "Some accounts", True), ObjectiveMark("admin", "Admin", False)),
                        own_steps(own))

    listed = [(line.key, line.name, line.group, line.done) for line in lines(matchup, missions, {"search", "admin"})]

    assert listed == [("visit", "Visit the site", "step", False), ("search", "Ask the search page", "step", True)][:2 * shown] + [
        ("some", "Some accounts", "objective", True), ("admin", "Admin", "objective", False)]


def step(**given):
    return {**STEPS[0], **given}


@pytest.mark.parametrize("given, refused", [
    ({}, [("m", "not_a_list")]),
    (["visit"], [("m[0]", "not_an_object")]),
    ([STEPS[0], step()], [("m[1].key", "duplicate_key")]),
    ([step(key="Bad Key"), step(key=5)], [("m[0].key", "not_a_key"), ("m[1].key", "not_a_key")]),
    ([step(name=" ", extra=1), step(key="b", name=5)], [("m[0].extra", "unknown_field"), ("m[0].name", "required"), ("m[1].name", "required")]),
    ([STEPS[4]], [("m[0].check", "loot_not_taken")]),
    *([[step(check=check)], [("m[0].check", "not_a_check")]] for check in (
        "request search", "request /a b", "command nmap -sV", "command ", "loot now", "shell ls", None)),
])
def test_a_broken_step_is_refused_at_its_own_path(given, refused):
    assert [(error.path, error.code) for error in step_errors(given, "m", takes_loot=False)] == refused
