import argparse
import copy
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

from sandbox import openstack

ROOT = Path(__file__).resolve().parents[2]
RUN = subprocess.run
STUBS = {
    "systemctl": '#!/bin/sh\n[ "$1" = is-enabled ] || exit 2\n'
                 'cat "$STUB_STATES/units/$2" 2>/dev/null || echo not-found\n',
    "systemd-analyze": '#!/bin/sh\n[ "$1" = condition ] || exit 2\n'
                       '[ -e "$STUB_STATES/needs-update${2#ConditionNeedsUpdate=}" ]\n',
    "rsyslogd": '#!/bin/sh\n[ "$1" = -N1 ] && [ ! -e "$STUB_STATES/rsyslog-invalid" ]\n',
}
GRUB_WITH_INITRAMFS = ("menuentry 'Kali GNU/Linux' {\n\tlinux\t/boot/vmlinuz root=UUID=4e1d ro quiet\n"
                       "\tinitrd\t/boot/initrd.img\n}\nmenuentry 'Advanced options' {\n\tlinux\t/boot/vmlinuz\n}\n")
GRUB_FIRST_ENTRY_WITHOUT_INITRAMFS = ("menuentry 'Kali GNU/Linux' {\n\tlinux\t/boot/vmlinuz root=UUID=4e1d ro quiet\n"
                                      "}\nmenuentry 'Advanced options' {\n\tlinux\t/boot/vmlinuz\n"
                                      "\tinitrd\t/boot/initrd.img\n}\n")
GRUB_FORCED_PARTUUID = ('if [ "${initrdfail}" = 1 ]; then\n  set initrdfail=\nfi\n'
                        "menuentry 'Ubuntu' {\n\tlinux\t/boot/vmlinuz root=PARTUUID=9a7c ro quiet\n}\n")
GRUB_PLAIN = "menuentry 'Ubuntu' {\n\tlinux\t/boot/vmlinuz root=UUID=4e1d ro\n\tinitrd\t/boot/initrd.img\n}\n"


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


def install_of(role):
    return (ROOT / f"deploy/roles/{role}/install.sh").read_text(encoding="utf-8")


def dhcpcd_lines(role):
    held = ROOT / f"deploy/roles/{role}/dhcpcd-boot-time.conf"
    return [line for line in held.read_text(encoding="utf-8").splitlines() if line] if held.is_file() else []


def baked_state(role):
    idle = bake.IDLE_AT_BOOT.search(install_of(role))["units"].split()
    forced = "GRUB_FORCE_PARTUUID" in install_of(role)
    return {"needs update": set(), "units": {**{unit: "masked" for unit in idle}, "cloud-init-main.service": "enabled"},
            "dhcpcd.conf": ("hostname", *dhcpcd_lines(role), "slaac private"),
            "90-boot-time.cfg": (ROOT / f"deploy/roles/{role}/cloud-init.cfg").read_bytes(),
            "60-boot-time.cfg": 'GRUB_CMDLINE_LINUX_DEFAULT="console=ttyS0 quiet fsck.mode=skip"\n',
            "grub.cfg": GRUB_FORCED_PARTUUID if forced else GRUB_WITH_INITRAMFS, "rsyslog valid": True,
            "machine-id": "", "instance": False}


def spoiled(state, name):
    changed = copy.deepcopy(state)
    if name.startswith("no first-boot update of "):
        changed["needs update"].add(name.removeprefix("no first-boot update of "))
    elif name.endswith(" masked"):
        changed["units"][name.removesuffix(" masked")] = "enabled"
    elif name == "cloud-init reads the role's cloud-init.cfg":
        changed["90-boot-time.cfg"] += b"\n"
    elif name.startswith("dhcpcd.conf holds "):
        held = name.removeprefix("dhcpcd.conf holds ")
        changed["dhcpcd.conf"] = tuple(f"#{line}" if line == held else line for line in changed["dhcpcd.conf"])
    elif name == "cloud-init-main is enabled":
        changed["units"]["cloud-init-main.service"] = "disabled"
    elif name == "the kernel line is quiet":
        changed["60-boot-time.cfg"] = 'GRUB_CMDLINE_LINUX_DEFAULT="console=ttyS0 fsck.mode=skip"\n'
    elif name == "GRUB boots without the initramfs":
        changed["grub.cfg"] = GRUB_PLAIN
    elif name == "GRUB boots with the initramfs":
        changed["grub.cfg"] = GRUB_FIRST_ENTRY_WITHOUT_INITRAMFS
    elif name == "rsyslog's configuration is valid":
        changed["rsyslog valid"] = False
    elif name == "the machine id is empty":
        changed["machine-id"] = "5f1c0a9e2b7d4c36a8e1f0b2c3d4e5f6\n"
    elif name == "cloud-init's instance is cleaned":
        changed["instance"] = True
    else:
        raise AssertionError(f"the test has no way to leave {name!r} unbaked")
    return changed


def written(base, state):
    root, states, stubs = base / "root", base / "states", base / "stubs"
    for folder in (root / "etc/cloud/cloud.cfg.d", root / "etc/default/grub.d", root / "boot/grub",
                   root / "var/lib/cloud", states / "units", stubs):
        folder.mkdir(parents=True, exist_ok=True)
    (root / "etc/cloud/cloud.cfg.d/90-boot-time.cfg").write_bytes(state["90-boot-time.cfg"])
    (root / "etc/default/grub.d/60-boot-time.cfg").write_text(state["60-boot-time.cfg"])
    (root / "boot/grub/grub.cfg").write_text(state["grub.cfg"])
    (root / "etc/machine-id").write_text(state["machine-id"])
    (root / "etc/dhcpcd.conf").write_text("".join(f"{line}\n" for line in state["dhcpcd.conf"]))
    if state["instance"]:
        (root / "var/lib/cloud/instance").mkdir()
    for unit, enabled in state["units"].items():
        (states / "units" / unit).write_text(f"{enabled}\n")
    for where in state["needs update"]:
        (states / f"needs-update{where}").parent.mkdir(parents=True, exist_ok=True)
        (states / f"needs-update{where}").touch()
    if not state["rsyslog valid"]:
        (states / "rsyslog-invalid").touch()
    for name, text in STUBS.items():
        (stubs / name).write_text(text)
        (stubs / name).chmod(0o755)
    return {"PATH": f"{stubs}:{os.environ['PATH']}", "BUILDER_ROOT": str(root), "STUB_STATES": str(states)}


def answered(script, environment):
    return RUN(["sh", "-s"], input=script.encode(), env=environment, capture_output=True).stdout.decode()


def frozen(state):
    return tuple(sorted((name, tuple(sorted(value.items())) if isinstance(value, dict)
                         else tuple(sorted(value)) if isinstance(value, set) else value)
                        for name, value in state.items()))


ANSWERS = {}


def answer_on(base, state, script):
    key = (script, frozen(state))
    if key not in ANSWERS:
        ANSWERS[key] = answered(script, written(base, state))
    return ANSWERS[key]


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        if len(self.slept) > 1000:
            raise AssertionError("the bake kept waiting past every bound")
        self.now += seconds


class Cloud:
    def __init__(self, base, role="infra", state=None, standing_image="", standing_server="", snapshot="active",
                 install_exit=0, create_failures=0, ssh_failures=0, addresses=("10.20.0.70",), polls_to_stop=0,
                 after_stop="SHUTOFF"):
        self.calls, self.statuses = [], []
        self.base, self.state = base, baked_state(role) if state is None else state
        self.standing_image, self.standing_server, self.snapshot = standing_image, standing_server, snapshot
        self.install_exit, self.create_failures, self.ssh_failures = install_exit, create_failures, ssh_failures
        self.addresses, self.polls_to_stop, self.after_stop = list(addresses), polls_to_stop, after_stop
        self.stopped, self.status_at_snapshot = False, None

    def __call__(self, argv, stdin=None, check=True, shown=False):
        self.calls.append(argv)
        out, code = b"", 0
        if argv[0] == "openstack":
            words = argv[3:]
            if words[:2] == ["image", "list"]:
                out = self.standing_image.encode()
            elif words[:2] == ["server", "list"]:
                out = self.standing_server.encode()
            elif words[:2] == ["server", "create"] and self.create_failures:
                self.create_failures, code = self.create_failures - 1, 1
            elif words[:2] == ["server", "show"] and "addresses" in words:
                out = json.dumps({"addresses": {"cr-dev": self.addresses}}).encode()
            elif words[:2] == ["server", "show"]:
                out = self.status().encode()
            elif words[:2] == ["server", "stop"]:
                self.stopped = True
            elif words[:3] == ["server", "image", "create"]:
                self.status_at_snapshot = self.statuses[-1] if self.statuses else None
            elif words[:2] == ["image", "show"]:
                out = self.snapshot.encode()
        elif argv[-1] == "true" and self.ssh_failures:
            self.ssh_failures, code = self.ssh_failures - 1, 255
        elif argv[-1] == "sudo sh -s":
            out = answer_on(self.base, self.state, stdin.decode()).encode()
        elif argv[-1].endswith("install.sh"):
            code = self.install_exit
        return subprocess.CompletedProcess(argv, code, out, b"")

    def status(self):
        if not self.stopped:
            found = "ACTIVE"
        elif self.polls_to_stop:
            self.polls_to_stop, found = self.polls_to_stop - 1, "ACTIVE"
        else:
            found = self.after_stop
        self.statuses.append(found)
        return found

    def asked(self, *words):
        return [call for call in self.calls if call[0] == "openstack" and call[3:3 + len(words)] == list(words)]

    def remote(self):
        return [call[-1] for call in self.calls if call[0] == "ssh"]


def baked(cloud, role="infra", image="cr-test-bake9", clock=None):
    clock = clock or Clock()
    return bake.Bake(args(role, image), run=cloud, sleep=clock.sleep, clock=clock)


def through(job):
    job.refuse_what_stands()
    job.create()
    job.reached()
    job.installed()
    job.checked()
    job.snapshot()


def test_the_builder_carries_the_property_the_leftovers_cleanup_finds_builders_by(tmp_path):
    cloud = Cloud(tmp_path)

    through(baked(cloud))

    created = cloud.asked("server", "create")[0]
    assert bake.BUILDS == openstack.BUILDS
    assert created[created.index("--property") + 1] == f"{openstack.BUILDS}=cr-test-bake9"
    assert created[created.index("--network") + 1] == "cr-dev" and "--wait" in created
    assert created[:3] == ["openstack", "--os-cloud", "fsl-range"]


def test_a_bake_whose_checks_pass_snapshots_the_builder_and_deletes_it_once_the_image_is_active(tmp_path):
    cloud = Cloud(tmp_path)

    through(baked(cloud))

    order = [call[3:5] for call in cloud.calls if call[0] == "openstack"]
    assert order.index(["server", "stop"]) < order.index(["server", "image"]) < order.index(["server", "delete"])
    assert cloud.asked("server", "image", "create")[0][-3:] == ["--name", "cr-test-bake9", "bake-cr-test-bake9"]
    assert cloud.asked("server", "delete")[-1][-1] == "bake-cr-test-bake9"


def test_the_check_wrapper_prints_ok_for_a_command_that_passes_and_failed_for_one_that_fails():
    script = bake.check_script([("passes", "true"), ("fails", "false"), ("it's $HOME, \"quoted\"", "exit 0")])

    assert answered(script, {"PATH": os.environ["PATH"]}) == "ok passes\nfailed fails\nok it's $HOME, \"quoted\"\n"


@pytest.mark.parametrize("role", ["infra", "kali", "waf"])
def test_on_a_baked_builder_every_check_of_the_role_passes_and_the_bake_snapshots(tmp_path, role):
    cloud = Cloud(tmp_path, role=role)

    through(baked(cloud, role=role))

    assert len(cloud.asked("server", "image", "create")) == 1


@pytest.mark.parametrize("role", ["infra", "kali", "waf"])
def test_each_check_fails_on_a_builder_where_its_own_step_was_left_unbaked(tmp_path, role):
    expected = bake.checks(role)

    said = [answered(bake.check_script([(name, test)]), written(tmp_path / str(position),
                                                                spoiled(baked_state(role), name)))
            for position, (name, test) in enumerate(expected)]

    assert said == [f"failed {name}\n" for name, _ in expected]


@pytest.mark.parametrize("failing", ["dmesg.service masked", "GRUB boots without the initramfs",
                                     "the machine id is empty"])
def test_a_failed_check_keeps_the_builder_and_takes_no_snapshot(tmp_path, failing):
    cloud = Cloud(tmp_path, state=spoiled(baked_state("infra"), failing))

    with pytest.raises(bake.Refused, match=f"1 check\\(s\\) failed \\({failing}\\)"):
        through(baked(cloud))

    assert cloud.asked("server", "stop") == [] and cloud.asked("server", "delete") == []


def test_a_check_line_that_never_came_back_counts_as_failed():
    expected = bake.checks("waf")
    answered_lines = "".join(f"ok {name}\n" for name, _ in expected[:-1])

    assert bake.judged(answered_lines, expected) == [expected[-1][0]]


def test_a_failed_install_keeps_the_builder_and_runs_no_check(tmp_path):
    cloud = Cloud(tmp_path, install_exit=1)

    with pytest.raises(bake.Refused, match="install.sh failed"):
        through(baked(cloud))

    assert "sudo sh -s" not in cloud.remote() and cloud.asked("server", "delete") == []


def test_a_snapshot_that_is_not_active_keeps_the_builder(tmp_path):
    cloud = Cloud(tmp_path, snapshot="queued")

    with pytest.raises(bake.Refused, match="queued, not active"):
        through(baked(cloud))

    assert cloud.asked("server", "delete") == []


def test_an_image_name_glance_already_holds_is_refused_before_anything_is_made(tmp_path):
    cloud = Cloud(tmp_path, standing_image="5b1f\n")

    with pytest.raises(bake.Refused, match="already holds an image named cr-test-bake9"):
        through(baked(cloud))

    assert cloud.asked("server", "create") == []


def test_a_server_standing_under_the_builder_s_name_is_refused_before_anything_is_made(tmp_path):
    cloud = Cloud(tmp_path, standing_server="7c2e\n")

    with pytest.raises(bake.Refused, match="a server named bake-cr-test-bake9 stands"):
        through(baked(cloud))

    assert cloud.asked("server", "list")[0][3:6] == ["server", "list", "--name"]
    assert cloud.asked("server", "list")[0][6] == "^bake-cr-test-bake9$" and cloud.asked("server", "create") == []


def test_a_builder_that_did_not_come_up_is_deleted_before_each_new_try(tmp_path):
    cloud = Cloud(tmp_path, create_failures=2)
    clock = Clock()

    through(baked(cloud, clock=clock))

    made = [call[3:5] for call in cloud.calls if call[0] == "openstack" and call[3:5] in (["server", "create"],
                                                                                        ["server", "delete"])]
    assert made[:5] == [["server", "create"], ["server", "delete"]] * 2 + [["server", "create"]]
    assert clock.slept.count(30) == 2


def test_three_creates_that_fail_stop_the_bake_with_nothing_left_standing(tmp_path):
    cloud = Cloud(tmp_path, create_failures=3)

    with pytest.raises(bake.Refused, match="did not become ACTIVE in 3 attempts"):
        through(baked(cloud))

    assert len(cloud.asked("server", "create")) == 3 and len(cloud.asked("server", "delete")) == 3
    assert cloud.remote() == []


def test_the_role_goes_over_only_once_ssh_answers_and_cloud_init_is_done_and_install_sh_runs_as_root(tmp_path):
    cloud = Cloud(tmp_path, ssh_failures=2, addresses=("10.20.0.70", "10.20.0.71"))

    through(baked(cloud))

    remote = cloud.remote()
    assert remote[:3] == ["true"] * 3
    assert remote[3].startswith("sudo cloud-init status --wait")
    assert remote[4:6] == ["rm -rf /tmp/infra && tar -C /tmp -xf -", "sudo sh /tmp/infra/install.sh"]
    assert {call[-2] for call in cloud.calls if call[0] == "ssh"} == {"ubuntu@10.20.0.70"}


def test_a_builder_that_never_answers_ssh_stops_the_bake_after_the_ssh_wait(tmp_path):
    cloud = Cloud(tmp_path, ssh_failures=10 ** 6)
    clock = Clock()

    with pytest.raises(bake.Refused, match="gave no ssh in 900 s"):
        through(baked(cloud, clock=clock))

    assert 900 < clock.now <= 910 and set(cloud.remote()) == {"true"} and cloud.asked("server", "delete") == []


def test_the_snapshot_waits_until_the_stopped_builder_shows_shutoff(tmp_path):
    cloud = Cloud(tmp_path, polls_to_stop=3)

    through(baked(cloud))

    assert cloud.statuses[-4:] == ["ACTIVE"] * 3 + ["SHUTOFF"] and cloud.status_at_snapshot == "SHUTOFF"


@pytest.mark.parametrize("after_stop, waited", [("ERROR", (0, 0)), ("ACTIVE", (300, 305))])
def test_a_builder_that_does_not_shut_off_is_kept_and_no_snapshot_is_taken(tmp_path, after_stop, waited):
    cloud = Cloud(tmp_path, after_stop=after_stop)
    clock = Clock()

    with pytest.raises(bake.Refused, match=f"is {after_stop}, not SHUTOFF"):
        through(baked(cloud, clock=clock))

    assert cloud.asked("server", "image", "create") == [] and cloud.asked("server", "delete") == []
    assert waited[0] <= clock.now <= waited[1]


def test_the_key_and_the_cloud_entry_come_from_cloud_yaml_unless_given(tmp_path):
    settings_file = tmp_path / "cloud.yaml"
    settings_file.write_text("cloud: fsl-range\nkeys:\n  key_name: fsl-claude\n  key_file: ~/.ssh/fsl_claude\n")
    needed = ["infra", "cr-test-bake9", "--base", "ubuntu-24.04", "--network", "cr-dev", "--group", "cr-bake"]
    settings = bake.cloud_settings(settings_file)

    taken = bake.arguments(needed, settings)
    given = bake.arguments([*needed, "--key", "/keys/other", "--cloud", "other"], settings)
    cloud = Cloud(tmp_path / "builder")
    job = bake.Bake(taken, run=cloud, sleep=Clock().sleep, clock=Clock())
    job.create()
    job.reached()

    assert (taken.cloud, taken.key_name, taken.key) == ("fsl-range", "fsl-claude", "~/.ssh/fsl_claude")
    assert (given.cloud, given.key) == ("other", "/keys/other")
    ssh = next(call for call in cloud.calls if call[0] == "ssh")
    assert ssh[ssh.index("-i") + 1] == str(Path("~/.ssh/fsl_claude").expanduser())
    assert bake.cloud_settings(tmp_path / "absent.yaml") == {}


def test_a_bake_from_the_command_line_drops_the_os_variables_before_its_first_openstack_call(tmp_path, monkeypatch):
    cloud = Cloud(tmp_path)
    seen = []

    def run(argv, input=None, stdout=None, stderr=None):
        seen.append(sorted(name for name in os.environ if name.startswith("OS_")))
        return cloud(argv, stdin=input)

    for name in [name for name in os.environ if name.startswith("OS_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("OS_CLOUD", "another")
    monkeypatch.setenv("OS_AUTH_URL", "http://keystone.elsewhere:5000/v3")
    monkeypatch.setattr(bake.subprocess, "run", run)
    monkeypatch.setattr(bake.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(bake, "cloud_settings", lambda: {"cloud": "fsl-range", "key_name": "fsl-claude",
                                                         "key": "~/.ssh/fsl_claude"})

    assert bake.main(["infra", "cr-test-bake9", "--base", "ubuntu-24.04", "--network", "cr-dev",
                      "--group", "cr-bake"]) == 0
    assert seen and seen[0] == [] and all(names == [] for names in seen)
    assert cloud.calls[0][:3] == ["openstack", "--os-cloud", "fsl-range"]
    assert cloud.asked("server", "delete")[-1][-1] == "bake-cr-test-bake9"


@pytest.mark.parametrize("role", ["infra", "kali", "waf"])
def test_every_role_s_checks_follow_its_own_install_sh(role):
    install = install_of(role)
    names = [name for name, _ in bake.checks(role)]
    idle = bake.IDLE_AT_BOOT.search(install)["units"].split()

    assert idle and {f"{unit} masked" for unit in idle} <= set(names)
    assert ("GRUB boots without the initramfs" in names) == ("GRUB_FORCE_PARTUUID" in install)
    assert ("GRUB boots with the initramfs" in names) != ("GRUB_FORCE_PARTUUID" in install)
    assert ("rsyslog's configuration is valid" in names) == ("rsyslogd -N1" in install)
    assert [name for name in names if name.startswith("dhcpcd.conf holds ")] == [
        f"dhcpcd.conf holds {line}" for line in dhcpcd_lines(role)]
    assert bool(dhcpcd_lines(role)) == ("dhcpcd-boot-time.conf" in install)
    assert "cloud-init reads the role's cloud-init.cfg" in names and len(names) == len(set(names))


def test_the_check_script_is_valid_shell_for_every_role():
    for role in bake.roles():
        assert RUN(["sh", "-n"], input=bake.check_script(bake.checks(role)).encode()).returncode == 0


def test_the_role_goes_over_with_its_links_resolved():
    names = tarfile.open(fileobj=io.BytesIO(bake.role_tarball("infra"))).getmembers()
    rules = next(member for member in names if member.name == "infra/local.rules")

    assert rules.isfile() and not rules.issym()


def test_a_role_s_bytecode_stays_behind(tmp_path, monkeypatch):
    role = tmp_path / "infra"
    (role / "__pycache__").mkdir(parents=True)
    (role / "__pycache__" / "customers.cpython-312.pyc").write_bytes(b"\x00")
    (role / "install.sh").write_text("true\n")
    (role / "local.rules").write_text("alert ip any any -> any any (sid:1;)\n")
    (role / "linked.rules").symlink_to(role / "local.rules")
    monkeypatch.setattr(bake, "ROLES", tmp_path)

    members = tarfile.open(fileobj=io.BytesIO(bake.role_tarball("infra"))).getmembers()

    assert sorted(member.name for member in members) == ["infra", "infra/install.sh", "infra/linked.rules",
                                                         "infra/local.rules"]
    assert next(member for member in members if member.name == "infra/linked.rules").isfile()
