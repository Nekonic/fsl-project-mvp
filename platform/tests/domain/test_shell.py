import pytest

from domain import shell

SITE = "https://w1.example/"


@pytest.mark.parametrize("typed, tool", [
    (f"sqlmap -u '{SITE}?sort=id' --batch", "sqlmap"),
    (f"echo curl {SITE[:8]}other/; curl {SITE}; wget x", "curl"),
    (f"cat a|/usr/bin/curl {SITE} 2>&1 >out", "curl"),
    (f"curl {SITE.replace('w1', 'aw1')} && nmap w1.example.org", None),
    ("nmap w1.example", "nmap"),
    (f"sudo -u root FOO=1 timeout -s KILL 10 curl {SITE}", "curl"),
    (f"while true; do wget -q -O- {SITE}; done", "wget"),
    (f"for i in {SITE}; do echo $i; done", None),
    (f"bash -c 'for i in 1 2 3; do curl -s \"{SITE}?sort=id\"; sleep 3; done; echo'", "curl"),
    (f"clear; bash -c 'for i in $(seq 1 90); do echo $i $(curl -s -w \"%{{http_code}}\" \"{SITE}?page=$i\"); sleep 1; done'", "curl"),
    (f"echo `wget -qO- {SITE}`", "wget"),
    (f"echo \"$(curl {SITE} | (cat; id))\"", "curl"),
    (f"curl \"{SITE}?q=$(wget -qO- {SITE})\"", "curl"),
    (f"echo 'a' $( (id); curl {SITE} )", "curl"),
    (f"(echo $(curl {SITE}))", "curl"),
    (f"echo '$(curl {SITE})'", "echo"),
    (f"echo \"it's $(curl {SITE})\"", "curl"),
    (f"echo $(id '('; curl {SITE})", "curl"),
    (f"echo \"$(curl \"{SITE}?a=1&b=2\")\"", "curl"),
    (f"curl '{SITE}?q=1;2|3' -H 'unterminated", "curl"),
    (f"curl {SITE}?q=\\;ls\\' ; id", "curl"),
    (f"sudo curl -c jar.txt {SITE}", "curl"),
    ("echo $(" * 2_000 + f"curl {SITE}" + ")" * 2_000, "echo"),
    (f"bash probe.sh {SITE}", "probe.sh"),
])
def test_the_tool_is_the_program_that_sent_the_traffic_to_the_site(typed, tool):
    assert shell.tool_of(typed, ("172.16.0.9", "w1.example")) == tool


@pytest.mark.parametrize("typed, commands", [
    ("a; b&&c || d|e & f ;", ["a", "b", "c", "d", "e", "f"]),
    ("a >x 2>&1 &>y; b >&2 &", ["a >x 2>&1 &>y", "b >&2"]),
    ("(a; b | (c; d); e) && f", ["(a; b | (c; d); e)", "f"]),
    (")a ; b", [")a", "b"]),
    ("'a;b' c", ["'a;b' c"]),
    ("a&&'b;c'", ["a", "'b;c'"]),
    (">&2 a; b", [">&2 a", "b"]),
    ('"a\\\\"; b', ['"a\\\\"', "b"]),
    ("a 'b;\" c' \"d;' \\\" e\" f\\;g ; h", ["a 'b;\" c' \"d;' \\\" e\" f\\;g", "h"]),
])
def test_a_line_comes_apart_into_the_commands_the_shell_would_run_one_after_another(typed, commands):
    assert [typed[begin:end] for begin, end in shell.shell_commands(typed)] == commands


@pytest.mark.parametrize("typed, program", [
    ("for i in 1 2 3; do echo $i; done", "echo"), ("sudo -u root id", "id"), ("FOO=1; /usr/bin/env bash -c 'ls -l'", "ls"), ("FOO=1", None),
])
def test_a_command_with_no_traffic_is_named_by_its_first_program(typed, program):
    assert shell.program_of(typed) == program


@pytest.mark.parametrize("stored, typed", [
    ("sqlmap -u 'x' --data 'a='\"'\"'b'\"'\"''", "sqlmap -u 'x' --data \"a='b'\""),
    ("echo 'it'\"'\"'s $HOME'", "echo 'it'\"'\"'s $HOME'"),
])
def test_an_argument_quoted_around_its_quotes_is_shown_as_a_person_types_it(stored, typed):
    assert shell.as_typed(stored) == typed
