import base64
import json
import re

import pytest

from sandbox import openstack, service
from sandbox.runner import NotBaked, RangeUnavailable
from testing import fakecloud
from tests.shimmed import Host

SCRIPT = (fakecloud.ROOT / service.BAKE_SCRIPT).read_text()
DOCKER = """echo "$*" >> "$ROOT/log"
case "$*" in
  "image inspect"*) echo "3306/tcp 8080/tcp ";;
  inspect*) echo 172.17.0.2;;
  pull*) [ ! -e "$ROOT/refusing/pull" ];;
  cp*) mkdir -p "$ROOT/site" && cat "$3" > "$ROOT/site/${4#site:/}";;
  logs*) echo "the site said why";;
esac"""
CURL = """for asked; do :; done
case "$asked" in
  http://172.17.0.2:8080/|http://127.0.0.1/) [ ! -e "$ROOT/refusing/answer" ];;
  http://127.0.0.1/flag.txt) [ -e "$ROOT/refusing/flag" ] && cat "$ROOT/site/flag.txt";;
  *) exit 7;;
esac"""


@pytest.fixture
def builder(tmp_path):
    host = Host(tmp_path, docker=DOCKER, curl=CURL, sleep="", systemctl="",
                ip="echo default via 10.0.0.1 dev lo", **{"systemd-run": 'echo "sealed $*" >> "$ROOT/log"'})
    host.write("etc/docker/daemon.json")
    host.write("run/held")
    return host


def baked(host: Host) -> str:
    script = SCRIPT.replace("@site@", "dokuwiki/dokuwiki:stable").replace("/dev/console", str(host.write("console")))
    host.run(script.replace("/opt/range", f"{host.root}/opt/range"))
    return host.at("console").read_text()


def test_the_builder_serves_the_image_s_own_port_on_80_and_leaves_a_judge_that_puts_a_new_flag_in_the_site(builder):
    printed = baked(builder)

    assert "cr-bake-failed" not in printed
    assert "run -d --name site --restart always -p 80:8080 dokuwiki/dokuwiki:stable" in builder.log()
    assert re.search(r"^sealed .*; echo cr-bake-done >\S+; sleep 30; poweroff$", builder.log()[-1])
    judge = builder.at("opt/range/reset")
    assert judge.stat().st_mode & 0o777 == 0o700
    first, second = (json.loads(builder.run(str(judge)).stdout)["values"]["flag"] for _ in range(2))
    assert first != second and re.fullmatch(r"FLAG\{[0-9a-f]{32}\}", second)
    assert builder.at("site/flag.txt").read_text() == f"{second}\n"


@pytest.mark.parametrize("step", ["pull", "answer", "flag"])
def test_a_builder_that_cannot_go_on_names_its_step_and_is_not_sealed(builder, step):
    builder.write(f"refusing/{step}")

    printed = baked(builder)

    assert printed.splitlines()[-2:] == ["the site said why", f"cr-bake-failed {step}"]
    assert not any(one.startswith("sealed ") for one in builder.log())


class Baking(fakecloud.Cloud):
    def __init__(self):
        super().__init__()
        self.asked, self.console, self.errors, self.saved = [], ("pulling", "cr-bake-done"), 0, ("active",)
        self.networks.append({"id": "net-platform", "name": "cr-platform", "tags": []})
        self.ports.append({"id": "port-own", "device_id": fakecloud.PLATFORM, "network_id": "net-platform", "tags": [],
                           "fixed_ips": []})

    def get(self, path, query):
        code, answer = super().get(path, query)
        if path == "/v2/images" and self.saved and any(image["id"] == "made" for image in self.images):
            made = next(image for image in self.images if image["id"] == "made")
            made["status"], self.saved = self.saved[0], self.saved[1:]
            return code, {"images": [image for image in self.images if image["status"] != "gone"]}
        return code, answer

    def post(self, path, body):
        if path == "/servers":
            self.asked.append(body["server"])
            self.errors, status = max(0, self.errors - 1), "ERROR" if self.errors else "ACTIVE"
            self.servers.append({"id": f"builder-{len(self.asked)}", "status": status, "addresses": {}, **body["server"]})
            return 202, {"server": {"id": f"builder-{len(self.asked)}"}}
        if path.endswith("/action") and "createImage" in body:
            self.images.append({"id": "made", "name": body["createImage"]["name"], "status": "queued"})
            return 202, None
        if path.endswith("/action"):
            printed, self.console = self.console[0], self.console[1:]
            if not self.console:
                self.servers[-1]["status"] = "SHUTOFF"
            return 200, {"output": printed}
        return super().post(path, body)


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setattr(openstack.time, "sleep", lambda seconds: None)
    made = Baking()
    with fakecloud.serving(made):
        yield made


def standing(cloud) -> list[str]:
    return [server["name"] for server in cloud.servers]


def test_a_site_image_is_the_snapshot_of_a_builder_on_the_platform_s_own_network_that_is_gone_afterwards(cloud):
    cloud.servers.append({"id": "left", "name": "cr-build-site-w4-v1-aaaaaa", "status": "ACTIVE", "metadata": {}})
    cloud.saved = ("queued", "saving", "active")

    assert fakecloud.adapter(cloud).bake("site-w3-v1-0a1b2c", "#!/bin/sh\n") == "made"

    [asked] = cloud.asked
    assert (asked["name"], asked["imageRef"], asked["flavorRef"], asked["networks"], asked["security_groups"]) == (
        "cr-build-site-w3-v1-0a1b2c", "img-infra", "flavor-small", [{"uuid": "net-platform"}], [{"name": "cr-egress"}])
    assert base64.b64decode(asked["user_data"]) == b"#!/bin/sh\n" and asked["metadata"] == {"cr_image": "site-w3-v1-0a1b2c"}
    assert standing(cloud) == ["cr-platform"]


@pytest.mark.parametrize("errors, builders, step", [(2, 3, None), (3, 3, "room")])
def test_a_builder_nova_found_no_place_for_is_tried_3_times(cloud, errors, builders, step):
    cloud.errors = errors

    try:
        found = fakecloud.adapter(cloud).bake("site-w3-v1-0a1b2c", "")
    except NotBaked as failed:
        found = failed.step

    assert (found, len(cloud.asked), standing(cloud)) == (step or "made", builders, ["cr-platform"])


def test_a_cloud_with_no_quota_left_builds_nothing_and_says_so(cloud):
    cloud.limits = {"maxTotalInstances": 1}

    with pytest.raises(NotBaked) as failed:
        fakecloud.adapter(cloud).bake("site-w3-v1-0a1b2c", "")

    assert (failed.value.step, cloud.asked) == ("room", [])


def test_a_failed_step_is_read_from_the_builder_s_console_with_the_lines_before_it(cloud):
    cloud.console = ("\n".join([*(f"line {n}" for n in range(9)), "pull access denied", "cr-bake-failed pull", "login: "]),)

    with pytest.raises(NotBaked) as failed:
        fakecloud.adapter(cloud).bake("site-w3-v1-0a1b2c", "")

    assert (failed.value.step, failed.value.told.splitlines()[-2:]) == ("pull", ["line 8", "pull access denied"])
    assert "line 1" not in failed.value.told and standing(cloud) == ["cr-platform"]


def test_a_builder_that_went_off_before_its_script_ended_is_no_site_image(cloud):
    cloud.console = ("pulling layer 2 of 14", "pulling layer 3 of 14")

    with pytest.raises(NotBaked) as failed:
        fakecloud.adapter(cloud).bake("site-w3-v1-0a1b2c", "")

    assert (failed.value.step, failed.value.told, standing(cloud)) == (
        "stopped", "pulling layer 3 of 14", ["cr-platform"])
    assert "made" not in {image["id"] for image in cloud.images}


@pytest.mark.parametrize("status", ["killed", "deleted", "gone"])
def test_a_snapshot_glance_lost_ends_the_wait_at_once(cloud, status):
    cloud.saved = ("saving", status)

    with pytest.raises(NotBaked) as failed:
        fakecloud.adapter(cloud).bake("site-w3-v1-0a1b2c", "")

    assert (failed.value.step, standing(cloud)) == ("image", ["cr-platform"])


def test_a_platform_on_no_network_outside_the_range_says_what_is_missing(cloud):
    cloud.ports = [port for port in cloud.ports if port["id"] != "port-own"]

    with pytest.raises(RangeUnavailable, match="no network of the platform VM"):
        fakecloud.adapter(cloud).bake("site-w3-v1-0a1b2c", "")


def test_only_the_site_images_of_one_wargame_that_nothing_names_are_deleted(cloud, monkeypatch):
    names = {"old": "site-w3-v1-0a1b2c", "kept": "site-w3-v2-0a1b2c", "other": "site-w31-v1-0a1b2c",
             "hand": "site-w3-old", "target": "w3-board-v1"}
    cloud.images += [{"id": ident, "name": name, "status": "active"} for ident, name in names.items()]
    monkeypatch.setattr(service.substrate, "whole_range", lambda: fakecloud.adapter(cloud))

    assert service.drop_site_images("w3", {"kept"}) == ["old"]

    assert {image["id"] for image in cloud.images} >= set(names) - {"old"}
    assert "old" not in {image["id"] for image in cloud.images}
