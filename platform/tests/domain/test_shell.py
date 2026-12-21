import pytest

from domain import shell

W1_HOSTS = ("w1.range.fsl.aps.or.kr",)


@pytest.mark.parametrize(("typed", "tool"), [
    ("bash -c 'for i in 1 2 3 4 5 6; do curl -s -o /dev/null \"https://w1.range.fsl.aps.or.kr/?sort=id\"; sleep 3; done; echo'",
     "curl"),
    ("bash -c 'curl -s https://w1.range.fsl.aps.or.kr/'", "curl"),
    ("timeout 10 curl https://w1.range.fsl.aps.or.kr/", "curl"),
    ("while true; do wget -q -O- https://w1.range.fsl.aps.or.kr/; done", "wget"),
    ("sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id' --batch", "sqlmap"),
    ("clear; bash -c 'for i in $(seq 1 90); do echo $i $(curl -s -o /dev/null -w \"%{http_code}\" "
     "\"https://w1.range.fsl.aps.or.kr/?sort=title&page=$i\"); sleep 1; done'", "curl"),
    ("echo `wget -qO- https://w1.range.fsl.aps.or.kr/`", "wget"),
    ("curl \"https://w1.range.fsl.aps.or.kr/?q=$(echo x)\"", "curl"),
])
def test_the_tool_cell_names_the_program_that_sent_the_traffic_inside_loops_and_bash_c(typed, tool):
    assert shell.tool_of(typed, W1_HOSTS) == tool, (
        "review r39 2.5: round 1028's debrief named the tool 'do' for a curl inside a bash -c loop")


@pytest.mark.parametrize(("typed", "tool"), [
    ("sudo -u root sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id' --batch", "sqlmap"),
    ("sudo --user root curl https://w1.range.fsl.aps.or.kr/", "curl"),
    ("timeout -s KILL 10 curl https://w1.range.fsl.aps.or.kr/", "curl"),
    ("nice -n 5 nmap w1.range.fsl.aps.or.kr", "nmap"),
])
def test_the_tool_cell_skips_the_value_a_wrapper_option_takes(typed, tool):
    assert shell.tool_of(typed, W1_HOSTS) == tool
    assert shell.program_of(typed) == tool


@pytest.mark.parametrize(("typed", "program"), [
    ("for i in 1 2 3; do echo $i; done", "echo"),
    ("sudo -u root id", "id"),
])
def test_a_command_s_program_is_not_a_shell_keyword_or_an_option_value(typed, program):
    assert shell.program_of(typed) == program
