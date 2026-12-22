import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

SEAM = Path(__file__).resolve().parents[2] / "test/range.py"
found = importlib.util.spec_from_file_location("acceptance_range", SEAM)
seam = importlib.util.module_from_spec(found)
sys.modules[found.name] = seam
found.loader.exec_module(seam)


@pytest.fixture
def docker(monkeypatch):
    asked = []

    def answering(returncode=0, stdout="", stderr="", raises=None):
        def run(command, **kwargs):
            asked.append(list(command))
            if raises is not None:
                raise raises
            return types.SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)

        monkeypatch.setattr(seam, "subprocess", types.SimpleNamespace(
            run=run, SubprocessError=subprocess.SubprocessError, TimeoutExpired=subprocess.TimeoutExpired))
        return asked

    return answering


def platform_answer(code, said=""):
    return f"{seam.PLATFORM_ANSWER}{json.dumps({'exit_code': code, 'output': f'{chr(10)}{seam.STDOUT_END}{chr(10)}{said}'})}\n"


@pytest.mark.parametrize("role, said", [
    (seam.ATTACKER, {"stdout": platform_answer(1, "nmap: not found")}),
    (seam.SCORER, {"stderr": f"nmap: not found{seam.EXIT_MARK}1\n"}),
])
def test_an_acceptance_check_reads_a_command_that_failed_as_failed(docker, role, said):
    docker(**said)

    ran = seam.ThroughPlatform().run(role, ["sh", "-c", "command -v nmap"])

    assert (ran.ok, ran.exit_code) == (False, 1) and "not found" in ran.stderr


@pytest.mark.parametrize("role", [seam.ATTACKER, seam.SCORER])
@pytest.mark.parametrize("failure", [
    {"returncode": 1, "stderr": "Error: No such container: cr-platform"}, {"returncode": 0},
    {"raises": FileNotFoundError("docker")}, {"raises": subprocess.TimeoutExpired(cmd="docker", timeout=8)},
])
def test_an_acceptance_check_never_takes_a_range_it_could_not_reach_for_a_request_that_was_blocked(docker, role, failure):
    docker(**failure)

    with pytest.raises(seam.RangeUnavailable):
        seam.ThroughPlatform().run(role, ["curl", "https://w1.range.fsl.aps.or.kr/"])


def test_an_acceptance_command_goes_to_the_allocation_it_names(docker):
    asked = docker(stdout=platform_answer(0))

    seam.ThroughPlatform().run(seam.ATTACKER, ["true"], allocation=3)
    seam.ThroughPlatform().run(seam.SENSOR, ["true"], allocation=4)

    assert [(argv[argv.index("run_on_role") + 1], argv[-2:]) for argv in asked] == [
        (seam.ATTACKER, ["--allocation", "3"]), (seam.SENSOR, ["--allocation", "4"])]


def test_commands_sent_side_by_side_overlap_and_each_is_read_with_its_own_output_and_exit_code(tmp_path):
    met = tmp_path / "met"
    commands = [["sh", "-c", f"until [ -e {met} ]; do sleep 0.05; done; printf 'a\\nb'"], ["sh", "-c", "exit 3"],
                ["sh", "-c", f"touch {met}; echo \"it's\""]]

    ran = subprocess.run(seam.side_by_side(commands), capture_output=True, text=True, timeout=30)

    assert [(one.exit_code, one.stdout) for one in seam.parts(ran.stdout, 3)] == [(0, "a\nb"), (3, ""), (0, "it's\n")]
    with pytest.raises(seam.RangeUnavailable):
        seam.parts(ran.stdout, 4)


@pytest.mark.parametrize("command, said, status", [
    (["/bin/sh", "-c", "echo 200; echo warn >&2; exit 4"], "200\n", (4, "warn\n")), (["/nonexistent/tool", "--flag"], "", (127,))])
def test_a_command_s_own_exit_code_is_read_back_from_a_real_shell(command, said, status):
    wrapped = seam.through_shell(command)
    ran = subprocess.run(["/bin/sh", *wrapped[1:]], capture_output=True, text=True, timeout=30)

    assert ran.stdout == said and seam.reported(ran.stderr)[:len(status)] == status
