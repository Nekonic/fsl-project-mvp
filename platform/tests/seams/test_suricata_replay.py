import os
import pathlib
import shutil
import subprocess

import pytest

from cr import config
from sandbox import suricata
from sandbox.runner import Ran

ROOT = pathlib.Path(__file__).resolve().parents[3]
PROBES = ROOT / "platform/tests/fixtures/pcaps"
SQLI_URI_RULE = next(line for line in (ROOT / "deploy/suricata/rules/board.rules").read_text().splitlines()
                     if "sid:9000001;" in line and not line.startswith("#"))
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


def test_recorded_pcaps_staged_with_the_bundles_zero_mtime_still_alert_in_one_suricata_run(sensor, tmp_path):
    found = suricata.offline_test(SQLI_URI_RULE + "\n", local_node, sensor,
                                  staged_like_the_bundle(tmp_path / "pcaps-staged"), "test-real")

    assert [alert["rule"] for alert in found["board-sqli-search"]] == ["9000001"], (
        "Suricata's pcap directory mode reads no file whose mtime is 0, the mtime the staged bundle carries")
    assert found["board-normal-search"] == []
