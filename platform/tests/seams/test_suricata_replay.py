import json
import os
import pathlib
import shutil
import subprocess

import pytest

from cr import config
from sandbox import suricata
from sandbox.runner import Ran
from telemetry import elastic

ROOT = pathlib.Path(__file__).resolve().parents[3]
PROBES = ROOT / "platform/tests/fixtures/pcaps"
SQLI_URI_RULE = next(line for line in (ROOT / "deploy/suricata/rules/board.rules").read_text().splitlines()
                     if "sid:9000001;" in line and not line.startswith("#"))
NO_BUFFER_RULE = 'alert tcp any any -> any any (msg:"no buffer"; content:"OR+1%3D1"; sid:7; rev:1;)'
CASES = ("board-sqli-search", "board-normal-search")


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)


def local_node(argv, stdin=None, timeout=60.0):
    done = subprocess.run(argv, input=stdin.encode() if isinstance(stdin, str) else stdin,
                          capture_output=True, timeout=timeout, check=False)
    return Ran(done.returncode, done.stdout.decode(errors="replace") + done.stderr.decode(errors="replace"))


@pytest.fixture
def sensor(tmp_path):
    if shutil.which("docker") is None or docker("image", "inspect", config.SURICATA_IMAGE).returncode != 0:
        pytest.skip("no Docker with the pinned Suricata image here")
    return config.SensorConfig(name="cr-ids", settings_file=str(ROOT / "deploy/roles/infra/suricata.yaml"),
                               scratch=str(tmp_path / "ruletest"))


def staged_like_the_bundle(folder: pathlib.Path) -> dict[str, str]:
    folder.mkdir()
    staged = {}
    for case in CASES:
        pcap = folder / f"{case}.pcap"
        shutil.copyfile(PROBES / f"{case}.pcap", pcap)
        os.utime(pcap, (0, 0))
        staged[case] = str(pcap)
    return staged


def test_recorded_pcaps_alert_in_one_suricata_run_and_a_rule_that_names_no_buffer_is_tied_to_its_request_too(
        sensor, tmp_path):
    written = []

    def node(argv, **given):
        if argv[0] == "rm":
            written.extend(map(json.loads, pathlib.Path(argv[-1], "out/eve.json").read_text().splitlines()))
        return local_node(argv, **given)

    found = suricata.offline_test(f"{SQLI_URI_RULE}\n{NO_BUFFER_RULE}\n", node, sensor,
                                  staged_like_the_bundle(tmp_path / "pcaps-staged"), "test-real")

    assert {alert["rule"] for alert in found["board-sqli-search"]} == {"7", "9000001"}, (
        "Suricata's pcap directory mode reads no file whose mtime is 0, the mtime the staged bundle carries")
    assert found["board-normal-search"] == []
    requests = elastic.transaction_joins([("", one) for one in written])
    assert [requests[f"{one['flow_id']}/{one.get('tx_id')}"]["marker"] for one in written
            if one["event_type"] == "alert"] == ["probe-f10221f2cb2e"] * 2
