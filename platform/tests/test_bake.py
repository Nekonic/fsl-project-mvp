import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
BAKE = ROOT / "bin/bake"
IMAGE = "cr-test-bake9"
BUILDER = f"bake-{IMAGE}"


class Cloud:
    def __init__(self, module, trouble):
        self.module, self.trouble = module, trouble
        self.images = {IMAGE: "active"} if trouble == "image stands" else {}
        self.servers = {BUILDER: "ACTIVE"} if trouble == "server stands" else {}
        self.now, self.installed, self.failures = 0.0, [], {"two creates fail": 2, "every create fails": 9}.get(trouble, 0)

    def sleep(self, seconds):
        self.now += seconds
        if self.servers.get(BUILDER) == "stopping" and self.trouble != "never shuts off":
            self.servers[BUILDER] = "SHUTOFF"

    def run(self, argv, input=None, stdout=None, stderr=None):
        assert not [name for name in os.environ if name.startswith("OS_")], "they would bake into another project"
        code, said = self.ssh(argv[-1], input) if argv[0] == "ssh" else self.openstack(argv[3:])
        return subprocess.CompletedProcess(argv, code, said.encode(), b"")

    def openstack(self, argv):
        match argv:
            case ["image", "list", "--name", name, *_]:
                return 0, name if name in self.images else ""
            case ["server", "list", "--name", pattern, *_]:
                return 0, "\n".join(name for name in self.servers if f"^{name}$" == pattern)
            case ["server", "create", *_]:
                self.failures -= 1
                self.servers[BUILDER] = "ERROR" if self.failures >= 0 else "ACTIVE"
                return int(self.failures >= 0), ""
            case ["server", "delete", "--wait", name]:
                del self.servers[name]
                return 0, ""
            case ["server", "show", name, "-f", "json", "-c", "addresses"]:
                return 0, json.dumps({"addresses": {"cr-dev": ["10.20.0.70"]}})
            case ["server", "show", name, *_]:
                return 0, self.servers[name].replace("stopping", "ACTIVE")
            case ["server", "stop", name]:
                self.servers[name] = "stopping"
                return 0, ""
            case ["server", "image", "create", "--wait", "--name", image, name]:
                assert self.servers[name] == "SHUTOFF", "a running disk is snapshotted half written"
                self.images[image] = "queued" if self.trouble == "snapshot queued" else "active"
                return 0, ""
            case ["image", "show", image, *_]:
                return 0, self.images.get(image, "")
        raise AssertionError(argv)

    def ssh(self, command, stdin):
        if command == "true":
            return (255 if self.trouble == "no ssh" or self.now < 20 else 0), ""
        if command.endswith("tar -C /tmp -xf -"):
            self.sent = tarfile.open(fileobj=io.BytesIO(stdin)).getmembers()
        if command.endswith("install.sh"):
            return int(self.trouble == "install fails"), ""
        if command == "sudo sh -s":
            names = [name for name, _ in self.module.checks("infra")]
            answered = [f"ok {name}" for name in names]
            if self.trouble == "check fails":
                answered[1] = f"failed {names[1]}"
            return 0, "\n".join(answered[:-1] if self.trouble == "answer cut short" else answered)
        return 0, ""


@pytest.fixture
def bake(monkeypatch):
    loader = SourceFileLoader("cr_bake", str(BAKE))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    monkeypatch.setenv("OS_AUTH_URL", "http://another.keystone:5000/v3")

    def baked(trouble=""):
        cloud = Cloud(module, trouble)
        with pytest.MonkeyPatch.context() as loading:
            loading.setitem(sys.modules, "time", SimpleNamespace(sleep=cloud.sleep, monotonic=lambda: cloud.now))
            loader.exec_module(module)
        module.subprocess = SimpleNamespace(run=cloud.run, PIPE=subprocess.PIPE)
        module.shutil = SimpleNamespace(which=lambda name: name)
        return cloud, lambda: module.main(
            ["infra", IMAGE, "--base", "ubuntu-24.04", "--network", "cr-dev", "--group", "cr-bake", "--key-name", "k",
             "--key", "~/.ssh/k", "--cloud", "fsl-range"])

    return baked


@pytest.mark.parametrize("trouble", ["", "two creates fail"])
def test_a_bake_leaves_an_active_image_and_no_builder_and_hands_the_role_over_with_its_links_resolved(bake, trouble):
    cloud, run = bake(trouble)

    assert run() == 0

    assert (cloud.images, cloud.servers) == ({IMAGE: "active"}, {})
    assert "infra/local.rules" in {member.name for member in cloud.sent if member.isfile()}


@pytest.mark.parametrize("trouble, said, builder", [
    ("install fails", "install.sh failed", True),
    ("check fails", "1 check.s. failed", True),
    ("answer cut short", "1 check.s. failed", True),
    ("never shuts off", "is ACTIVE, not SHUTOFF", True),
    ("snapshot queued", "is queued, not active", True),
    ("no ssh", "gave no ssh in 900 s", True),
    ("every create fails", "did not become ACTIVE in 3 attempts", False),
    ("image stands", f"already holds an image named {IMAGE}", False),
    ("server stands", f"a server named {BUILDER} stands", True),
])
def test_a_bake_that_fails_makes_no_active_image_and_keeps_only_a_builder_worth_a_look(bake, trouble, said, builder):
    cloud, run = bake(trouble)
    held = dict(cloud.images)

    with pytest.raises(SystemExit, match=said):
        run()

    assert {name for name, status in cloud.images.items() if status == "active"} == set(held)
    assert (BUILDER in cloud.servers) == builder
