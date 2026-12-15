import pytest

from domain.missions import (
    COMMAND,
    LOOT,
    OBJECTIVE,
    REQUEST,
    STEP,
    Check,
    MissionLine,
    Missions,
    ObjectiveMark,
    Step,
    Trail,
    check_of,
    lines,
    own_steps,
    programs_in,
    shows_steps,
    step_errors,
    steps_done,
    steps_of,
)

VISIT = Step("visit", "visit the site", Check(REQUEST, "/"))
SEARCH = Step("search", "ask the search page", Check(REQUEST, "/search/"))
SCAN = Step("scan", "scan with nmap", Check(COMMAND, "nmap"))
SQLMAP = Step("sqlmap", "run sqlmap", Check(COMMAND, "sqlmap"))
HAND_IN = Step("loot", "hand in loot", Check(LOOT))
ALL = (VISIT, SEARCH, SCAN, SQLMAP, HAND_IN)


@pytest.mark.parametrize("text, check", [
    ("request /search/", Check(REQUEST, "/search/")),
    ("command nmap", Check(COMMAND, "nmap")),
    ("loot", Check(LOOT)),
    ("request search", None),
    ("request /a b", None),
    ("command nmap -sV", None),
    ("command ", None),
    ("loot now", None),
    ("shell ls", None),
    (None, None),
])
def test_a_check_is_a_kind_and_its_value(text, check):
    assert check_of(text) == check


def test_nothing_done_before_any_action():
    assert steps_done(ALL, Trail()) == frozenset()


def test_a_request_under_the_prefix_does_the_step_whatever_it_answered():
    done = steps_done(ALL, Trail(paths=("/search/?q=x",)))

    assert done == {"visit", "search"}


def test_a_query_string_alone_does_not_reach_a_path():
    assert steps_done((SEARCH,), Trail(paths=("/?next=/search/",))) == frozenset()


def test_a_command_line_names_its_programs_after_prefixes_and_pipes():
    assert programs_in("sudo nmap -sV target") == {"nmap"}
    assert programs_in("FOO=1 /usr/bin/sqlmap -u x | tee out") == {"sqlmap", "tee"}
    assert programs_in("echo nmap; curl -s x && sqlmap -h") == {"echo", "curl", "sqlmap"}
    assert programs_in("echo 'unterminated") == {"echo"}
    assert programs_in("timeout 30 nmap -sV target") == {"nmap"}
    assert programs_in("proxychains4 -q nmap target") == {"nmap"}
    assert programs_in("sudo -u root nmap target") == {"nmap"}
    assert programs_in("proxychains sqlmap -u x") == {"sqlmap"}


@pytest.mark.parametrize(("line", "programs"), [
    ("sudo -u root sqlmap -u https://w1.range.fsl.aps.or.kr/ --batch", {"sqlmap"}),
    ("sudo -u whatweb id", {"id"}),
    ("sudo --user root nmap target", {"nmap"}),
    ("timeout -s KILL 10 curl x", {"curl"}),
    ("nice -n 5 nmap target", {"nmap"}),
    ("sudo -E nmap target", {"nmap"}),
    ("for i in 1 2 3; do curl x; done", {"curl"}),
    ("while true; do nmap target; done", {"true", "nmap"}),
    ("if curl -s x; then nmap target; else echo no; fi", {"curl", "nmap", "echo"}),
    ("! nmap target", {"nmap"}),
    ("case $x in a) nmap target;; esac", {"nmap"}),
])
def test_a_wrapper_option_s_value_and_a_shell_keyword_are_not_programs(line, programs):
    assert programs_in(line) == programs


@pytest.mark.parametrize(("line", "programs"), [
    ("cat urls.txt | xargs -I{} sqlmap -u {} --batch", {"cat", "sqlmap"}),
    ("xargs -n 1 -P 4 nmap -sV < hosts", {"nmap"}),
    ("watch -n 30 nmap -sV 10.0.0.1", {"nmap"}),
    ("watch 'nmap -sV 10.0.0.1'", {"nmap"}),
    ('bash -c "sqlmap -u x --batch"', {"bash", "sqlmap"}),
    ("sh -c 'sudo nmap target; curl x'", {"sh", "nmap", "curl"}),
    ("/bin/bash -lc 'nmap target'", {"bash", "nmap"}),
    ("bash script.sh", {"bash"}),
])
def test_a_program_xargs_watch_or_a_shell_s_command_string_runs_is_named(line, programs):
    assert programs_in(line) == programs


def test_sqlmap_through_xargs_and_nmap_through_watch_do_their_steps():
    commands = ("cat urls.txt | xargs -I{} sqlmap -u {} --batch", "watch -n 30 nmap -sV 10.0.0.1")
    assert steps_done((SCAN, SQLMAP), Trail(commands=commands)) == {"scan", "sqlmap"}


def test_a_program_inside_a_loop_does_the_command_step():
    assert steps_done((SCAN,), Trail(commands=("while true; do nmap -sV target; done",))) == {"scan"}
    assert steps_done((SCAN, SQLMAP), Trail(commands=("sudo -u sqlmap nmap target",))) == {"scan"}


def test_a_program_named_only_as_an_argument_does_not_count():
    assert steps_done((SCAN,), Trail(commands=("echo nmap",))) == frozenset()


def test_a_command_or_a_tool_run_does_the_command_step():
    assert steps_done(ALL, Trail(commands=("nmap -sV target",))) == {"scan"}
    assert steps_done(ALL, Trail(tools=("sqlmap",))) == {"sqlmap"}


def test_a_loot_submission_does_the_loot_step_even_when_refused():
    assert steps_done(ALL, Trail(loot_sent=True)) == {"loot"}


def test_the_wargame_s_steps_show_in_a_sandbox_round_only():
    assert shows_steps("sandbox", False)
    assert not shows_steps("atk_vs_bot", False) and not shows_steps("pvp", False)
    assert not shows_steps("def_vs_bot", False) and not shows_steps("", False)


def test_a_problem_s_own_steps_show_in_every_matchup():
    assert all(shows_steps(matchup, True) for matchup in ("sandbox", "atk_vs_bot", "pvp", "def_vs_bot"))


def test_only_a_non_empty_list_of_steps_is_the_problem_s_own():
    assert own_steps([{"key": "probe", "name": "probe", "check": "request /admin/"}])
    assert not own_steps(None) and not own_steps([]) and not own_steps("steps")


def test_lines_put_steps_before_objectives_and_objectives_follow_the_target():
    missions = Missions(steps=(VISIT, SCAN), objectives=(ObjectiveMark("partial", "some accounts", True),
                                                         ObjectiveMark("admin", "the admin account", False)))

    assert lines("sandbox", missions, {"scan"}) == (
        MissionLine("visit", "visit the site", STEP, False),
        MissionLine("scan", "scan with nmap", STEP, True),
        MissionLine("partial", "some accounts", OBJECTIVE, True),
        MissionLine("admin", "the admin account", OBJECTIVE, False),
    )


def test_outside_a_sandbox_round_only_objectives_are_lines():
    missions = Missions(steps=(VISIT,), objectives=(ObjectiveMark("partial", "some accounts", False),))

    assert [line.group for line in lines("atk_vs_bot", missions, {"visit"})] == [OBJECTIVE]


def test_a_problem_s_own_steps_are_lines_in_a_practice_round():
    missions = Missions(steps=(VISIT,), objectives=(ObjectiveMark("partial", "some accounts", False),),
                        own_steps=True)

    assert [(line.group, line.done) for line in lines("pvp", missions, {"visit"})] == [(STEP, True), (OBJECTIVE, False)]


def test_a_step_done_does_not_mark_an_objective():
    missions = Missions(steps=(HAND_IN,), objectives=(ObjectiveMark("partial", "some accounts", False),))

    assert [line.done for line in lines("sandbox", missions, {"loot"})] == [True, False]


def test_step_list_errors_name_each_broken_field():
    given = [
        {"key": "visit", "name": "visit", "check": "request /"},
        {"key": "visit", "name": "again", "check": "request /a"},
        {"key": "Bad Key", "name": "", "check": "shell ls", "extra": 1},
        {"key": "loot", "name": "loot", "check": "loot"},
        "not a step",
    ]

    found = {(error.path, error.code) for error in step_errors(given, "missions", takes_loot=False)}

    assert found == {
        ("missions[1].key", "duplicate_key"),
        ("missions[2].key", "not_a_key"),
        ("missions[2].name", "required"),
        ("missions[2].check", "not_a_check"),
        ("missions[2].extra", "unknown_field"),
        ("missions[3].check", "loot_not_taken"),
        ("missions[4]", "not_an_object"),
    }


def test_a_good_list_has_no_errors_and_reads_back_as_steps():
    given = [{"key": "visit", "name": "visit the site", "check": "request /"},
             {"key": "loot", "name": "hand in loot", "check": "loot"}]

    assert step_errors(given, "missions", takes_loot=True) == []
    assert steps_of(given) == (VISIT, HAND_IN)


def test_an_empty_list_is_allowed_and_a_non_list_is_not():
    assert step_errors([], "round.missions", takes_loot=True) == []
    assert [error.code for error in step_errors({}, "round.missions", takes_loot=True)] == ["not_a_list"]
