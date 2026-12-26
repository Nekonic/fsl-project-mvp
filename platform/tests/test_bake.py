import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tarfile
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.shimmed import Host

ROOT = Path(__file__).resolve().parents[2]
BAKE = ROOT / "bin/bake"
SETTINGS = (ROOT / "deploy/openstack/cloud.example.yaml").read_text()
MADE = re.compile(r"(infra|shop)-\d{8}-\d{6}")


class Cloud:
    def __init__(self, module, trouble):
        self.module, self.trouble = module, trouble
        self.images, self.servers, self.asked, self.sent, self.steps, self.places = {}, {}, [], {}, [], []
        self.now, self.boots, self.failures = 0.0, 1, {"two creates fail": 2, "every create fails": 9}.get(trouble, 0)

    def sleep(self, seconds):
        self.now += seconds
        for name, state in self.servers.items():
            if state == "stopping" and self.trouble != "never shuts off":
                self.servers[name] = "SHUTOFF"

    def run(self, argv, stdin=None, stdout=None, stderr=None):
        if argv[0] == "git":
            return subprocess.CompletedProcess(argv, 0, b"0123abcd", b"")
        assert not [name for name in os.environ if name.startswith("OS_")], "they would bake into another project"
        self.asked.append(argv)
        if argv[0] == "ssh":
            code, said = self.ssh(argv[-2], argv[-1], stdin)
        else:
            code, said = self.openstack(argv[3:])
        return subprocess.CompletedProcess(argv, code, said.encode(), b"")

    def openstack(self, argv):
        match argv:
            case ["server", "create", *_, name, "-f", "value", "-c", "status"]:
                self.failures -= 1
                self.servers[name] = "ERROR" if self.failures >= 0 else "ACTIVE"
                return int(self.failures >= 0), ""
            case ["server", "delete", "--wait", name]:
                del self.servers[name]
                return 0, ""
            case ["server", "show", "this-machine", *_]:
                here = json.dumps({"addresses": {"dev": ["10.20.0.5"]}})
                return (1, "") if self.trouble == "elsewhere" else (0, here)
            case ["server", "show", name, "-f", "json", "-c", "addresses"]:
                return 0, json.dumps({"addresses": {"dev": ["10.20.0.70"]}})
            case ["server", "show", name, *_]:
                return 0, self.servers[name].replace("stopping", "ACTIVE")
            case ["server", "stop", name]:
                self.servers[name] = "stopping"
                return 0, ""
            case ["server", "image", "create", "--wait", "--name", image, "--property", "commit=0123abcd", name]:
                assert self.servers[name] == "SHUTOFF", "a running disk is snapshotted half written"
                self.images[image] = "queued" if self.trouble == "snapshot queued" else "active"
                return 0, ""
            case ["image", "show", image, *_]:
                return 0, json.dumps({"id": "id-of-it", "status": self.images[image]})
        raise AssertionError(argv)

    def ssh(self, login, command, stdin):
        if command.startswith("cat /proc/"):
            up = self.trouble != "no ssh" and self.now >= 20 and not (self.trouble == "never back" and self.boots > 1)
            return (0 if up else 255), f"boot {self.boots}"
        if command.endswith("tar -C /tmp -xf -"):
            with tarfile.open(fileobj=stdin) as archive:
                self.sent = {member.name: member.isfile() for member in archive.getmembers()}
        if step := re.search(r"noninteractive /tmp/\w+/(\S+)( .*)?$", command):
            self.steps.append((step[1], shlex.split(step[2] or "")))
            self.places.append(re.search(r"cd (\S+)", command)[1])
            return int(self.trouble == "install fails" and step[1] == "install.sh"), ""
        if "/opt/range/reset" in command and "check()" not in command:
            assert self.boots == 2, "the values are read from the site as a range boots it"
            return {"reset fails": (1, ""), "reset prints nothing": (0, '{"values": {}}'),
                    "reset prints no JSON": (0, "admin hash")}.get(self.trouble, (0, '{"values": {"admin": "hash"}}'))
        if "systemctl reboot" in command:
            self.boots += 1
        if command.startswith("curl"):
            assert self.boots == 2, "a site that only runs until the reboot would pass"
            return 0, "502" if self.trouble == "site down" else "302"
        if "check()" in command:
            script, name = shlex.split(command)[3], shlex.split(command)[5:]
            assert name in ([], ["shop", "ubuntu", "reset"]) and script.rstrip().endswith("echo checked")
            self.checked = [shlex.split(line)[1] for line in script.splitlines() if line.startswith("check ")]
            return 0, {"check fails": "ok one\nfailed two\nchecked", "answer cut short": "ok one"}.get(
                self.trouble, "ok one\nok two\nchecked")
        return 0, ""


@pytest.fixture
def module(monkeypatch, tmp_path):
    loader = SourceFileLoader("cr_bake", str(BAKE))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    monkeypatch.setitem(sys.modules, "cr_bake", module)
    loader.exec_module(module)
    module.CLOUD = tmp_path / "cloud.yaml"
    module.CLOUD.write_text(SETTINGS)
    module.THIS_MACHINE = tmp_path / "instance-id"
    module.THIS_MACHINE.write_text("this-machine\n")
    return module


@pytest.fixture
def bake(monkeypatch, module):
    monkeypatch.setenv("OS_AUTH_URL", "http://another.keystone:5000/v3")

    def baked(trouble=""):
        cloud = Cloud(module, trouble)
        module.time = SimpleNamespace(sleep=cloud.sleep, monotonic=lambda: cloud.now)
        module.subprocess = SimpleNamespace(run=cloud.run, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL)
        module.shutil = SimpleNamespace(which=lambda name: name)
        return cloud, lambda *argv: module.main([str(word) for word in argv])

    return baked


@pytest.fixture
def shop(tmp_path):
    folder = tmp_path / "shop/image"
    (folder / "range").mkdir(parents=True)
    (folder / "image.yaml").write_text("base: ubuntu-22.04\nport: 8443\n")
    (folder / "install.sh").write_text("#!/bin/sh\n")
    (folder / "range/reset").write_text("#!/bin/sh\n")
    return folder


INFRA = ROOT / "deploy/roles/infra"


@pytest.mark.parametrize("trouble", ["", "two creates fail"])
def test_a_role_s_bake_leaves_an_active_image_and_no_builder_and_names_it_in_cloud_yaml(bake, module, trouble):
    cloud, run = bake(trouble)

    assert run(INFRA) == 0

    [(image, status)] = cloud.images.items()
    assert MADE.fullmatch(image) and status == "active" and cloud.servers == {} and cloud.boots == 1
    assert cloud.sent["infra/local.rules"], "a link would dangle on the builder"
    assert cloud.steps == [("install.sh", [])]
    masked = re.search(r'^IDLE_AT_BOOT="(.*)"', (INFRA / "install.sh").read_text(), re.M)[1].split()
    assert {*(f"{unit} masked" for unit in masked), "GRUB boots without the initramfs"} < set(cloud.checked)
    before, after = SETTINGS.splitlines(), module.CLOUD.read_text().splitlines()
    assert [(old, new) for old, new in zip(before, after, strict=True) if old != new] == [
        ("    infra: cr-infra-bake1", f"    infra: {image}")]


def test_a_target_s_bake_takes_what_is_not_in_the_repo_sees_the_site_after_a_reboot_and_says_the_id(
        bake, module, shop, tmp_path, capsys):
    (tmp_path / "site.tar.gz").write_text("private")
    cloud, run = bake()

    assert run(shop, tmp_path / "site.tar.gz") == 0

    [image] = cloud.images
    assert MADE.fullmatch(image) and cloud.servers == {} and cloud.boots == 2
    assert cloud.sent["shop/install.sh"] and cloud.sent["shop/site.tar.gz"]
    assert cloud.steps == [(".image/prepare.sh", []), ("install.sh", []), (".image/finish.sh", [""])]
    [asked] = [argv[-1] for argv in cloud.asked if argv[-1].startswith("curl")]
    assert asked.endswith("https://127.0.0.1:8443/")
    [created] = [argv for argv in cloud.asked if argv[3:5] == ["server", "create"]]
    assert " --image ubuntu-22.04 --flavor dba.small --network dev " in " ".join(created)
    assert f"image {image}, id id-of-it" in capsys.readouterr().out and module.CLOUD.read_text() == SETTINGS


def test_a_compose_file_and_one_command_are_a_whole_folder(bake, tmp_path, capsys):
    folder = tmp_path / "shop"
    folder.mkdir()
    (folder / "compose.yaml").write_text("services: {}\n")
    (folder / "image.yaml").write_text("""values: db -e "SELECT name, hash FROM users"\n""")
    cloud, run = bake()

    assert run(folder) == 0

    assert cloud.steps == [(".image/prepare.sh", []), (".image/finish.sh", ['db -e "SELECT name, hash FROM users"'])]
    assert cloud.sent["shop/.image/reset"] and cloud.sent["shop/.image/boot/cloud-init.cfg"]
    [created] = [argv for argv in cloud.asked if argv[3:5] == ["server", "create"]]
    assert " --image ubuntu-24.04 " in " ".join(created)
    assert "reset prints 1 values" in capsys.readouterr().out

    (folder / "install.sh").write_text("#!/bin/sh\n")
    cloud, run = bake()
    assert run(folder) == 0
    assert cloud.places == ["/tmp/shop", "/opt/site", "/tmp/shop"], "docker compose there fills the site's own volumes"


@pytest.mark.parametrize("trouble, said, builder", [
    ("install fails", "install.sh failed", True),
    ("reset fails", "reset exited 1 with no values", True),
    ("reset prints nothing", "reset exited 0 with no values", True),
    ("reset prints no JSON", "reset exited 0 with no values", True),
    ("check fails", "checks failed .two.", True),
    ("answer cut short", "they stopped half way", True),
    ("never back", "gave no ssh in 900 s", True),
    ("site down", "no answer on port 8443 in 600 s after a reboot .last code 502", True),
    ("never shuts off", "is ACTIVE, not SHUTOFF", True),
    ("snapshot queued", "is queued, not active", True),
    ("no ssh", "gave no ssh in 900 s", True),
    ("every create fails", "did not become ACTIVE in 3 attempts", False),
    ("elsewhere", "name a network it reaches by ssh", False),
])
def test_a_bake_that_fails_makes_no_active_image_and_keeps_only_a_builder_worth_a_look(
        bake, shop, trouble, said, builder):
    cloud, run = bake(trouble)

    with pytest.raises(SystemExit, match=said):
        run(shop)

    assert "active" not in cloud.images.values()
    assert bool(cloud.servers) == builder


def windows(shop):
    (shop / "install.sh").rename(shop / "install.ps1")


@pytest.mark.parametrize("change, said", [
    (windows, "makes only Linux images for now"),
    (lambda shop: (shop / "install.sh").unlink(), "has no install.sh or compose.yaml"),
    (lambda shop: (shop / "range/reset").unlink(), "needs values, the command that prints"),
    (lambda shop: (shop / "image.yaml").write_text("values: cat /srv/members\n"), "both range/reset and values"),
    (lambda shop: (shop / "image.yaml").write_text("base: u\nprot: 80\n"), "nothing else"),
    (lambda shop: (shop / "a-link").symlink_to("../elsewhere"), "a-link cannot be read"),
    (lambda shop: None, "gone.tar.gz cannot be read"),
])
def test_a_folder_that_cannot_be_baked_is_refused_before_a_vm_is_made(bake, shop, change, said):
    cloud, run = bake()
    change(shop)

    with pytest.raises(SystemExit, match=said):
        run(shop, shop / "gone.tar.gz")

    assert cloud.asked == []


def test_a_role_with_no_line_in_cloud_yaml_is_refused_before_a_vm_is_made(bake, module):
    cloud, run = bake()
    module.CLOUD.write_text(SETTINGS.replace("    infra: cr-infra-bake1\n", ""))

    with pytest.raises(SystemExit, match="no line for infra under compute.images"):
        run(INFRA)

    assert cloud.asked == []


LEFT = {"etc/ssh/ssh_host_ed25519_key": "no ssh host key", "home/ubuntu/.ssh/authorized_keys": "no key of the builder",
        "root/.ssh/authorized_keys": "no key of the builder", "root/.bash_history": "no shell history",
        "home/ubuntu/.mysql_history": "no shell history", "tmp/shop/site.tar.gz": "no file of the build",
        "etc/slot.env": "no file of the build", "etc/machine-id": "the machine id is empty",
        "var/lib/cloud/instance": "cloud-init's instance is cleaned"}
JUDGES = ["the judge file reset is root's with mode 700", "the judge file check is root's with mode 700"]


@pytest.fixture
def builder(tmp_path):
    host = Host(tmp_path, **{name: "exit 0" for name in ("ldconfig", "systemd-sysusers", "journalctl", "fstrim")},
                **{"systemd-analyze": '[ ! -e "${2#*=}/.updated" ] || [ "$ROOT/usr" -nt "${2#*=}/.updated" ]',
                   "stat": 'echo "root $(/usr/bin/stat -c %a "$3")"',
                   "cloud-init": 'rm -f "$ROOT/var/lib/cloud/instance"'})
    host.at("usr").mkdir()
    host.write("etc/hosts", "127.0.1.1 bake-shop\n127.0.0.1 localhost\n")
    host.write("var/log/syslog", "accepted publickey")
    for judge in ("reset", "check"):
        host.write(f"opt/range/{judge}").chmod(0o700)
    script = re.sub(r"/(?=opt/range|tmp/)", f"{tmp_path}/", (ROOT / "deploy/image/seal.sh").read_text())

    def failed(*held, seals=True):
        ran = script if seals else re.sub(r"(?s)\n\{\n.*?\n\} >/dev/null", "", script)
        said = host.run(ran, "shop", "ubuntu", *held).stdout.splitlines()
        assert said.pop() == "checked"
        return [line.removeprefix("failed ") for line in said if not line.startswith("ok ")]

    return host, failed


@pytest.mark.parametrize("left", LEFT)
def test_what_a_builder_leaves_fails_its_check_until_it_is_sealed(builder, left):
    host, failed = builder
    host.write(left, "left by the build")

    assert failed(seals=False) == ["no first-boot update of etc", "no first-boot update of var", LEFT[left]]

    assert failed() == []
    assert (host.at("etc/hosts").read_text(), host.at("var/log/syslog").read_text()) == ("127.0.0.1 localhost\n", "")


def test_a_judge_file_another_account_may_run_or_one_that_was_not_installed_fails(builder):
    host, failed = builder
    host.at("opt/range/check").chmod(0o755)
    host.at("opt/range/reset").unlink()

    assert (failed("reset"), failed()) == (JUDGES, JUDGES[1:])


@pytest.fixture
def printed(tmp_path):
    def reset(command, **shims):
        said = {name: f'echo "{name} $*" >> "$ROOT/log"' for name in ("docker", "systemctl")}
        host = Host(tmp_path, **{**said, **shims})
        host.write("range/values", command)
        text = (ROOT / "deploy/image/reset").read_text()
        for old, new in (("/opt/range", tmp_path / "range"), ("/opt/site", tmp_path / "site"),
                         ("/var/lib/docker/volumes", tmp_path / "volumes"),
                         ("/run/site-used", tmp_path / "used"), ("SECONDS = 110", "SECONDS = 2")):
            assert old in text
            text = text.replace(old, str(new))
        ran = subprocess.run([sys.executable, "-c", text], capture_output=True, text=True, timeout=30, env=host.env,
                             stdin=subprocess.DEVNULL)
        return ran.returncode, ran.stdout and json.loads(ran.stdout)["values"], host.log()

    return reset


@pytest.mark.parametrize("command, values", [
    ("printf 'admin\\tpbkdf2$1$a b\\n\\nKim Jiwoo\\thash-j\\n'", {"admin": "pbkdf2$1$a b", "Kim Jiwoo": "hash-j"}),
    ("echo admin hash-a", {"admin": "hash-a"}),
    ("printf 'one-secret\\nanother\\n'", {"1": "one-secret", "2": "another"})])
def test_the_values_command_s_lines_become_what_the_platform_reads(printed, command, values):
    assert printed(command) == (0, values, [])


@pytest.mark.parametrize("command", ["true", "echo admin hash; exit 1", "sleep 9"])
def test_a_values_command_that_fails_or_prints_nothing_until_the_end_leaves_no_values(printed, command):
    assert printed(command) == (1, "", [])


def test_a_container_site_goes_back_each_round_to_what_it_was_in_the_bake(printed, tmp_path):
    held = [tmp_path / "site/compose.yaml", tmp_path / "volumes/db/_data/members", tmp_path / "volumes/metadata.db"]
    for path in held:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("first")
    start = ["docker compose up -d --pull never --no-build --force-recreate", "systemctl restart site-ready.service"]
    slow = '[ -e "$ROOT/up" ] && echo admin hash || { touch "$ROOT/up"; exit 1; }'

    assert printed(slow) == (0, {"admin": "hash"}, ["docker compose stop", *start])

    (tmp_path / "used").unlink()
    assert printed("echo admin hash")[2][3:] == [], "a range that has just booted is as the bake left it"

    for path in held:
        path.write_text("changed")
    (tmp_path / "volumes/db/_data/dropped").touch()
    assert printed(slow)[2][3:] == ["docker compose kill", *start]
    assert [path.read_text() for path in held] == ["first", "first", "changed"], "Docker's own file stays"
    assert not (tmp_path / "volumes/db/_data/dropped").exists()
