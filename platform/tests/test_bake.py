import argparse
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

from sandbox import openstack

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    loader = SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


bake = load("cr_bake", ROOT / "bin/bake")


def args(role="infra", image="cr-test-bake9"):
    return argparse.Namespace(role=role, image=image, base="ubuntu-24.04", network="cr-dev", group="cr-bake",
                              flavor="m1.medium", user="ubuntu", key_name="fsl-claude", key="~/.ssh/fsl_claude",
                              cloud="fsl-range")


class Cloud:
    def __init__(self, role="infra", standing_image="", checks_fail=(), snapshot="active", install_exit=0):
        self.calls = []
        self.role, self.standing_image, self.checks_fail = role, standing_image, set(checks_fail)
        self.snapshot, self.install_exit, self.status = snapshot, install_exit, "ACTIVE"

    def __call__(self, argv, stdin=None, check=True, shown=False):
        self.calls.append(argv)
        out, code = b"", 0
        if argv[0] == "openstack":
            words = argv[3:]
            if words[:2] == ["image", "list"]:
                out = self.standing_image.encode()
            elif words[:2] == ["server", "show"] and "addresses" in words:
                out = json.dumps({"addresses": {"cr-dev": ["10.20.0.70"]}}).encode()
            elif words[:2] == ["server", "show"]:
                out = self.status.encode()
            elif words[:2] == ["server", "stop"]:
                self.status = "SHUTOFF"
            elif words[:2] == ["image", "show"]:
                out = self.snapshot.encode()
        elif argv[-1] == "sudo sh -s":
            out = "".join(f"{'failed' if name in self.checks_fail else 'ok'} {name}\n"
                          for name, _ in bake.checks(self.role)).encode()
        elif argv[-1].endswith("install.sh"):
            code = self.install_exit
        return subprocess.CompletedProcess(argv, code, out, b"")

    def asked(self, *words):
        return [call for call in self.calls if call[0] == "openstack" and call[3:3 + len(words)] == list(words)]


def baked(cloud, role="infra", image="cr-test-bake9"):
    return bake.Bake(args(role, image), run=cloud, sleep=lambda seconds: None, clock=lambda: 0.0)


def through(job):
    job.refuse_what_stands()
    job.create()
    job.reached()
    job.installed()
    job.checked()
    job.snapshot()


def test_the_builder_carries_the_property_the_leftovers_cleanup_finds_builders_by():
    cloud = Cloud()

    through(baked(cloud))

    created = cloud.asked("server", "create")[0]
    assert bake.BUILDS == openstack.BUILDS
    assert created[created.index("--property") + 1] == f"{openstack.BUILDS}=cr-test-bake9"
    assert created[created.index("--network") + 1] == "cr-dev" and "--wait" in created
    assert created[:3] == ["openstack", "--os-cloud", "fsl-range"]


def test_a_bake_whose_checks_pass_snapshots_the_builder_and_deletes_it_once_the_image_is_active():
    cloud = Cloud()

    through(baked(cloud))

    order = [call[3:5] for call in cloud.calls if call[0] == "openstack"]
    assert order.index(["server", "stop"]) < order.index(["server", "image"]) < order.index(["server", "delete"])
    assert cloud.asked("server", "image", "create")[0][-3:] == ["--name", "cr-test-bake9", "bake-cr-test-bake9"]
    assert cloud.asked("server", "delete")[-1][-1] == "bake-cr-test-bake9"


@pytest.mark.parametrize("failing", ["dmesg.service masked", "GRUB boots without the initramfs",
                                     "the machine id is empty"])
def test_a_failed_check_keeps_the_builder_and_takes_no_snapshot(failing):
    cloud = Cloud(checks_fail={failing})

    with pytest.raises(bake.Refused, match=f"1 check\\(s\\) failed \\({failing}\\)"):
        through(baked(cloud))

    assert cloud.asked("server", "stop") == [] and cloud.asked("server", "delete") == []


def test_a_check_line_that_never_came_back_counts_as_failed():
    expected = bake.checks("waf")
    answered = "".join(f"ok {name}\n" for name, _ in expected[:-1])

    assert bake.judged(answered, expected) == [expected[-1][0]]


def test_a_failed_install_keeps_the_builder_and_runs_no_check():
    cloud = Cloud(install_exit=1)

    with pytest.raises(bake.Refused, match="install.sh failed"):
        through(baked(cloud))

    assert [call for call in cloud.calls if call[-1] == "sudo sh -s"] == [] and cloud.asked("server", "delete") == []


def test_a_snapshot_that_is_not_active_keeps_the_builder():
    cloud = Cloud(snapshot="queued")

    with pytest.raises(bake.Refused, match="queued, not active"):
        through(baked(cloud))

    assert cloud.asked("server", "delete") == []


def test_an_image_name_glance_already_holds_is_refused_before_anything_is_made():
    cloud = Cloud(standing_image="5b1f\n")

    with pytest.raises(bake.Refused, match="already holds an image named cr-test-bake9"):
        through(baked(cloud))

    assert cloud.asked("server", "create") == []


@pytest.mark.parametrize("role", ["infra", "kali", "waf"])
def test_every_role_s_checks_follow_its_own_install_sh(role):
    install = (ROOT / f"deploy/roles/{role}/install.sh").read_text()
    names = [name for name, _ in bake.checks(role)]
    idle = bake.IDLE_AT_BOOT.search(install)["units"].split()

    assert idle and {f"{unit} masked" for unit in idle} <= set(names)
    assert ("GRUB boots without the initramfs" in names) == ("GRUB_FORCE_PARTUUID" in install)
    assert ("GRUB boots with the initramfs" in names) != ("GRUB_FORCE_PARTUUID" in install)
    assert ("rsyslog's configuration is valid" in names) == ("rsyslogd -N1" in install)
    assert "cloud-init reads the role's cloud-init.cfg" in names and len(names) == len(set(names))


def test_the_check_script_is_valid_shell_for_every_role():
    for role in bake.roles():
        assert subprocess.run(["sh", "-n"], input=bake.check_script(bake.checks(role)).encode()).returncode == 0


def test_the_role_goes_over_with_its_links_resolved():
    names = tarfile.open(fileobj=io.BytesIO(bake.role_tarball("infra"))).getmembers()
    rules = next(member for member in names if member.name == "infra/local.rules")

    assert rules.isfile() and not rules.issym()
    assert [member.name for member in names if "__pycache__" in member.name] == []
