import json
import pathlib
import re
import subprocess

import pytest
import yaml

from cr import config
from sandbox import suricata
from sandbox.runner import Ran, RangeUnavailable
from testing.fakes import FakeRunner, eve

ROOT = pathlib.Path(__file__).resolve().parents[3]
RELOADED = '{"message":"done","return":"OK"}\n'
BUSY = '{"message":"Reload already in progress","return":"NOK"}\n'
BEFORE = 'alert http any any -> any any (msg:"before"; sid:9000910; rev:1;)\n'
AFTER = 'alert http any any -> any any (msg:"after"; sid:9000911; rev:1;)\n'
SENSOR = config.SensorConfig(name="edge-ids", rules="/usr/local/etc/suricata/rules/cr.rules")


class Sensor:
    def __init__(self, reload=Ran(0, RELOADED), check=Ran(0, ""), write=Ran(0, "")):
        self.reload, self.check, self.write = reload, check, write
        self.live, self.reloads, self.checked = BEFORE, 0, []

    def __call__(self, argv, stdin=None, timeout=60.0):
        said = " ".join(argv)
        if "suricata -T" in said:
            scratch = re.search(r"-S (\S+)", said)[1]
            self.checked.append((scratch, stdin))
            return Ran(self.check.exit_code, self.check.output.replace("SCRATCH", scratch))
        if argv == ["cat", SENSOR.rules]:
            return Ran(0, self.live)
        if said.endswith(f"cat > {SENSOR.rules}"):
            self.live = stdin if self.write.ok else self.live
            return self.write
        assert argv == list(SENSOR.reload)
        self.reloads += 1
        return self.reload


@pytest.mark.parametrize("reply", [RELOADED, '{"message": "done", "return": "OK"}\n'], ids=["rust", "python"])
def test_checked_rules_are_live_once_either_suricatasc_confirms_the_reload(reply):
    sensor = Sensor(reload=Ran(0, reply))

    suricata.apply(AFTER, sensor, SENSOR)

    assert (sensor.live, sensor.reloads) == (AFTER, 1)
    [(scratch, given)] = sensor.checked
    assert given == AFTER and scratch.startswith("/tmp/"), "the self-test reads a scratch copy, not the live file"


@pytest.mark.parametrize("sensor, said", [
    (Sensor(reload=Ran(0, BUSY)), "Reload already in progress"),
    (Sensor(reload=Ran(1, "Unable to connect socket")), "Unable to connect socket"),
    (Sensor(reload=Ran(0, "")), "rolled back"),
    (Sensor(write=Ran(1, "No space left on device")), "could not write"),
])
def test_rules_the_sensor_did_not_confirm_leave_the_previous_ones_live(sensor, said):
    with pytest.raises(suricata.RuleApplyError, match=said):
        suricata.apply(AFTER, sensor, SENSOR)

    assert sensor.live == BEFORE


def test_refused_rules_never_go_live_and_are_told_with_the_line_of_the_learner_s_own_file():
    sensor = Sensor(check=Ran(1, 'E: detect: error parsing signature "alert x" from file SCRATCH at line 16\n'))

    with pytest.raises(suricata.RuleSyntax) as refused:
        suricata.apply(AFTER, sensor, SENSOR)

    [error] = refused.value.errors
    assert (error.path, error.line) == (SENSOR.rules, 16) and f"from file {SENSOR.rules} at line 16" in error.params["message"]
    assert (sensor.live, sensor.reloads) == (BEFORE, 0)


@pytest.mark.parametrize("output, errors", [
    ("i: suricata: This is Suricata version 8.0.7 RELEASE running in SYSTEM mode\n"
     'E: detect-parse: Signature missing required value "sid".\n'
     'E: detect: error parsing signature "alert http x" from file /tmp/c.rules at line 3\n'
     "E: detect-parse: unknown rule keyword 'nosuch'.\n"
     'E: detect: error parsing signature "alert http y" from file /tmp/c.rules at line 7\n'
     "E: suricata: Loading signatures failed.\n",
     [(3, 'E: detect-parse: Signature missing required value "sid".'),
      (7, "E: detect-parse: unknown rule keyword 'nosuch'.")]),
    ("Segmentation fault", [(None, "Segmentation fault")]),
])
def test_each_rule_suricata_refuses_is_one_error_with_its_reason_and_its_line(output, errors):
    found = suricata.checked(AFTER, Sensor(check=Ran(1, output)), SENSOR)

    assert [(error.line, error.message) for error in found] == errors


def test_a_sensor_that_cannot_be_reached_is_not_a_bad_rule_set():
    with pytest.raises(RangeUnavailable):
        suricata.checked(AFTER, FakeRunner().fail("suricata", RangeUnavailable("gone")), SENSOR)


def test_the_starting_rules_need_the_sensor_s_confirmation():
    sensor = Sensor()
    suricata.seed(AFTER, sensor, SENSOR)
    assert (sensor.live, sensor.reloads) == (AFTER, 1)

    with pytest.raises(suricata.RuleApplyError, match="starting rule set"):
        suricata.seed(AFTER, Sensor(reload=Ran(0, BUSY)), SENSOR)


def test_the_sensor_s_settings_open_the_reload_socket_load_the_editor_s_file_and_name_each_pcap():
    for shipped in ("deploy/suricata/suricata.yaml", "deploy/roles/infra/suricata.yaml"):
        settings = yaml.safe_load((ROOT / shipped).read_text())
        assert settings["unix-command"]["enabled"] is True, shipped
        assert f"{settings['default-rule-path']}/{settings['rule-files'][0]}" == config.SensorConfig(name="x").rules
        assert list(settings["outputs"][0]) == ["eve-log"], "the replay sets outputs.0.eve-log.pcap-file"


PCAPS = {"board-sqli-union": "/var/lib/cr-probes/w1/board-sqli-union.pcap",
         "board-normal-search": "/var/lib/cr-probes/w1/board-normal-search.pcap"}


def test_a_rule_test_replays_every_pcap_in_one_run_away_from_the_live_sensor():
    node = FakeRunner().answer("docker run", "\n".join([
        eve({"pcap_filename": "/scratch/pcaps/board-sqli-union.pcap",
             "alert": {"signature_id": 9000911, "signature": "after"},
             "http": {"request_headers": [{"name": "X-Request-ID", "value": "step-1"}]}}),
        eve({"pcap_filename": "/scratch/pcaps/another.pcap", "alert": {"signature_id": 1, "signature": "x"}}),
        json.dumps({"event_type": "http", "pcap_filename": "/scratch/pcaps/board-normal-search.pcap"}), "not json"]))

    assert suricata.offline_test(AFTER, node, SENSOR, PCAPS, "test-7") == {
        "board-normal-search": [], "board-sqli-union": [{"rule": "9000911", "signature": "after", "marker": "step-1"}]}

    [replay] = node.matching("docker run")
    assert replay.text.count("docker run") == 1, "each start of suricata costs seconds"
    assert SENSOR.image in replay.text and "--network none" in replay.text
    assert "ln /var/lib/cr-probes/w1/$name /var/lib/cr-ruletest/test-7/pcaps/$name" in replay.text
    assert "touch /var/lib/cr-ruletest/test-7/pcaps/$name" in replay.text, (
        "suricata -r over a folder reads no pcap whose mtime is 0, the mtime the staged bundle carries")
    assert node.sent[0].stdin == AFTER and node.sent[-1].argv == ["rm", "-rf", "/var/lib/cr-ruletest/test-7"]
    everything = "\n".join(node.texts())
    assert not any(live in everything for live in (SENSOR.live_logs + "/", SENSOR.rules, "reload-rules"))


@pytest.mark.parametrize("scratch, run, pcaps", [
    ("/var/log/suricata", "run-1", PCAPS), ("/var/log/suricata/scratch", "run-1", PCAPS), ("/var", "log", PCAPS),
    ("/var/lib/cr-ruletest", "../etc", PCAPS), ("/var/lib/cr-ruletest", "run-1", {"c; rm -rf /": "/p/c.pcap"}),
    ("/var/lib/cr-ruletest", "run-1", {"c": "/p/$(id).pcap"}),
    ("/var/lib/cr-ruletest", "run-1", {"a": "/p/a.pcap", "b": "/q/b.pcap"}),
])
def test_a_rule_test_that_would_leave_its_scratch_runs_nothing(scratch, run, pcaps):
    node = FakeRunner()

    with pytest.raises(ValueError):
        suricata.offline_test(AFTER, node, config.SensorConfig(name="x", scratch=scratch), pcaps, run)
    assert node.sent == []


def test_a_capture_is_ready_once_tcpdump_listens_and_ends_by_its_own_pid():
    path = "/var/lib/cr-probes/w1/board-sqli-union.pcap"
    node = FakeRunner().answer("tcpdump", "4242\n")

    held = suricata.capture(node, SENSOR, path, 30)
    suricata.stop_capture(node, held)

    started, stopped = node.texts()
    assert held == suricata.Capture(pid=4242, path=path)
    assert f"tcpdump --immediate-mode -i {SENSOR.interface} -Z root -U -s 0 -w {path}" in started
    assert started.index("until grep -q 'listening on'") < started.index("echo $pid") and "kill -INT 4242" in stopped
    with pytest.raises(suricata.RulesUnreadable, match="No such device"):
        suricata.capture(FakeRunner().answer("tcpdump", "tcpdump: dmz: No such device", 1), SENSOR, path, 5)


@pytest.mark.parametrize("extra", [0, 1])
def test_a_terminal_s_rule_file_of_two_million_bytes_is_read_whole_and_a_longer_one_refused_unread(tmp_path, extra):
    text = BEFORE * (2_000_000 // len(BEFORE)) + "#" * (2_000_000 % len(BEFORE) + extra)
    laid = pathlib.Path(f"{tmp_path}/ids{SENSOR.rules}")
    laid.parent.mkdir(parents=True)
    laid.write_text(text)
    (tmp_path / "ids" / "at").write_text("1800000000.5\n")

    def here(argv, stdin=None, timeout=60.0):
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return Ran(done.returncode, done.stdout)

    found = suricata.reloaded(here, config.SensorConfig(name="x", rules=SENSOR.rules, snapshot=str(tmp_path / "ids")))

    assert (found.at, found.size, found.text) == (1800000000.5, 2_000_000 + extra, "" if extra else text)
    assert len(suricata.snapshot_refusals(found)) == extra
