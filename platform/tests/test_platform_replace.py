import importlib
import io
import json
import os
import re
import select
import shlex
import signal
import subprocess
import sys
import tarfile
import termios
import time
import urllib.error
import urllib.request
from contextlib import suppress
from fcntl import ioctl
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "bin/cloud"

ADDRESS = "10.10.10.21"
PUSHED, HELD, UNPUSHED = "1" * 40, "2" * 40, "3" * 40
WHOLE = "CREATE_COMPLETE"
PASSWORD = "openstack-password-placeholder"
TOKEN = "claude-token-placeholder"
SESSION_SECRET = "session-secret-placeholder"
JUMP_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\njump-key-placeholder\n"
RANGE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nrange-key-placeholder\n"
TURNSTILE_SECRET = "turnstile-secret-placeholder"
DNS_TOKEN = "dns-token-placeholder"
OPENSTACK_ENV = ("CR_OPENSTACK_USER=cr\nCR_OPENSTACK_MAX_RANGES=0\n"
                 "CR_OPENSTACK_IMAGES=kali=cr-kali-bake1 waf=cr-waf-bake1 infra=cr-infra-bake1\n"
                 "CR_OPENSTACK_FLAVORS=kali=dba.small waf=dba.small infra=dba.small target=dba.small\n")

FIRST_BOOT = {"opt/cr/HEAD": PUSHED, "opt/cr/.env": f"CR_IMAGE_TAG={PUSHED}\n", "opt/cr/openstack-password": "",
              "opt/cr/claude-oauth-token": "", "opt/cr/openstack.env": OPENSTACK_ENV}
SERVING = {**FIRST_BOOT, "opt/cr/HEAD": HELD, "opt/cr/.env": f"CR_IMAGE_TAG={HELD}\nCR_LOG_LEVEL=info\n",
           "opt/cr/openstack-password": PASSWORD, "opt/cr/claude-oauth-token": TOKEN,
           "data/ssh/id_ed25519": RANGE_KEY, "data/ssh/known_hosts": "10.31.0.9 ssh-ed25519 AAAA\n",
           "data/jump/ssh_host_ed25519_key": JUMP_KEY, "data/jump/ssh_host_ed25519_key.pub": "ssh-ed25519 AAAA jump\n",
           "data/secret-key": SESSION_SECRET, "data/probes/w1.json": "the recorded probe",
           "etc/letsencrypt/live/range/fullchain.pem": "the range's certificate"}
CARRIED = ("data/ssh/known_hosts", "data/jump/ssh_host_ed25519_key", "data/jump/ssh_host_ed25519_key.pub",
           "data/secret-key")

MOVED = re.compile(r"(?<![\w./}])/(opt|data|root|etc|var|tmp|usr/local)\b")
TOOLS = ("sh", "bash", "cat", "grep", "sed", "mkdir", "rm", "rmdir", "mv", "cp", "tar", "test", "seq")
SHIMS = {
    "sudo": 'exec "$@"',
    "sleep": "exit 0",
    "cloud-init": "exit 0",
    "systemd-run": "exit 0",
    "systemctl": '[ ! -e "$VM/unbooted" ]',
    "ssh-keygen": "echo ssh-ed25519 AAAA",
    "install": '[ "$1 $2 $3 $4" = "-m 600 -o 10001" ] && umask 077 && : > "$6"',
    "git": """shift 2
case "$1" in rev-parse) echo "$(cat "$VM/opt/cr/HEAD")";; checkout) printf %s "$4" > "$VM/opt/cr/HEAD";; esac""",
    "docker": """
refused() { [ ! -e "$VM/$1" ] || { echo toomanyrequests >&2; exit 1; }; }
refused silent
case "$*" in
  "ps "*) [ ! -e "$VM/running" ] || echo 4f1c2d9e8a7b; exit 0;;
  "inspect "*) [ -e "$VM/running" ] && echo true; exit 0;;
  "exec -i cr-postgres bash -s") refused running; refused unrestorable; cat > "$VM/restored"; exit 0;;
  "exec "*) [ -e "$VM/running" ] || exit 1; while [ "$1" != cr-platform ]; do shift; done; shift; exec "$@";;
  "pull "*) refused unpullable; exit 0;;
  "load "*|"tag "*) echo "$*" >> "$VM/images"; exit 0;;
esac
shift 3
case "$*" in
  "config --services") printf 'postgres\\nplatform\\nbots\\ncollector\\n';;
  "pull --quiet") refused uncomposable;;
  "run "*) exec bash -s;;
  "stop platform") rm -f "$VM/running";;
  "start platform") : > "$VM/running";;
  "up "*)
    [ ! -e "$VM/stuck" ] || { echo "dependency failed" >&2; exit 1; }
    : > "$VM/running"
    case "$*" in *--force-recreate*)
      rm -rf "$VM/started"; mkdir "$VM/started"; cp -rp "$VM/opt" "$VM/data" "$VM/started/"
    esac
    echo "$*" >> "$VM/brought-up";;
esac""",
}


class Vm:
    def __init__(self, root: Path, files: dict[str, str], stored: bool, running: bool, docker: bool = True):
        self.root = root
        for folder in ("bin", "opt/cr", "data", "tmp", "etc", "usr/local/sbin"):
            (root / folder).mkdir(parents=True)
        for tool in TOOLS:
            (root / "bin" / tool).symlink_to(f"/bin/{tool}")
        for name, body in SHIMS.items():
            if docker or name != "docker":
                self.script(f"bin/{name}", body)
        self.script("usr/local/sbin/cr-tls-install", 'echo "${RENEWED_LINEAGE##*/}" > "$VM/certificate-installed"')
        for name, held in files.items():
            self.write(name, held)
        if stored:
            (root / "var/lib/docker/volumes/cr_storedata/_data").mkdir(parents=True)
        if running:
            self.write("running")

    def script(self, name, body):
        (self.root / name).write_text(f"#!/bin/sh\n{body}\n")
        (self.root / name).chmod(0o755)

    def write(self, name, held=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(held)
        path.chmod(0o600)

    def shell(self, command, stdin=None):
        return subprocess.run(["/bin/sh", "-c", MOVED.sub(rf"{self.root}/\1", command)], input=stdin or b"",
                              capture_output=True, cwd=self.root, env={"PATH": str(self.root / "bin"), "VM": str(self.root)})

    def holds(self, name) -> bool:
        return (self.root / name).exists()

    def read(self, name) -> str:
        return (self.root / name).read_text(errors="replace") if self.holds(name) else ""

    def mode(self, name) -> int:
        return (self.root / name).stat().st_mode & 0o777

    def files(self, within="") -> dict[str, str]:
        base = self.root / within
        return {str(path.relative_to(base)): path.read_text(errors="replace") for path in sorted(base.rglob("*"))
                if path.is_file() and not str(path.relative_to(self.root)).startswith(("bin/", "usr/"))}


class Answer(io.BytesIO):
    status = 200


class HeatSaid(str):
    pass


class Range:
    def __call__(self, verb, path):
        return 200, {"slots": [], "removed": [], "kept_ready": 0}

    def operation(self, operation_id, body=None, **named):
        return 200, [{"id": "w1", "version": {"number": 1, "check_result": {"state": "passed"}}, "passed_version": 1}]


class World:
    def __init__(self, folder: Path, patch):
        self.folder, self.backups = folder, folder / "backups"
        self.now, self.events, self.commands = 0.0, [], []
        self.stacks, self.vms, self.servers, self.builders, self.booting = {}, {}, {}, [], {}
        self.floating, self.management, self.keypair, self.made = None, "", "", ""
        self.troubles, self.held = set(), None
        self.write("home/.ssh/fsl_claude", "the operator's key")
        self.write("home/.ssh/fsl_claude.pub", "ssh-ed25519 AAAAmine me@laptop\n")
        self.write("home/.ssh/fsl-platform", RANGE_KEY)
        self.write("work/turnstile.txt", f"site = site-key\nsecret = {TURNSTILE_SECRET} \n")
        self.write("work/cloudflare-dns-token", f" {DNS_TOKEN}\n")
        self.write("home/.config/openstack/clouds.yaml", yaml.safe_dump({"clouds": {"fsl-range": {
            "auth": {"auth_url": "http://10.10.10.10:5000", "username": "fsl-range", "password": PASSWORD,
                     "project_name": "fsl-range", "user_domain_name": "Default", "project_domain_name": "Default"},
            "region_name": "RegionOne", "interface": "public"}}}))
        self.settings()
        for name, value in {"HOME": str(folder / "home"), "CR_WORK_DIR": str(folder / "work"), "OS_CLOUD": "",
                            "OS_CLIENT_CONFIG_FILE": ""}.items():
            patch.setenv(name, value)
        patch.setattr(urllib.request, "urlopen", self.urlopen)
        patch.setattr(requests.Session, "request", lambda session, method, url, **sent: self.api(url))
        importlib.import_module("bots.signin")
        with pytest.MonkeyPatch.context() as loading:
            loading.setitem(sys.modules, "time", SimpleNamespace(**{**vars(time), "sleep": self.sleep,
                                                                    "monotonic": lambda: self.now}))
            loading.setitem(sys.modules, "subprocess", SimpleNamespace(**{**vars(subprocess), "run": self.run}))
            loader = SourceFileLoader("cr_cloud_command", str(COMMAND))
            self.module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
            loader.exec_module(self.module)
        self.module.Platform = lambda address: Range()
        self.module.rebuild.BACKUPS = self.backups
        self.module.rebuild.openstack_cli = lambda which=None: "openstack"

    def write(self, name, held):
        (self.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (self.folder / name).write_text(held)

    def settings(self, address=ADDRESS, **compute):
        document = yaml.safe_load((ROOT / "deploy/openstack/cloud.example.yaml").read_text())
        document["network"]["address"] = address
        document["compute"].update(compute)
        self.write("cloud.yaml", yaml.safe_dump(document))

    def cloud(self, *argv):
        self.module.main([*argv, "--cloud", str(self.folder / "cloud.yaml")])

    def stand(self, name="cr-platform", status=WHOLE, files=SERVING, stored=True, running=True, docker=True) -> Vm:
        self.stacks[name], self.servers[f"server-of-{name}"] = status, "ACTIVE"
        self.vms[name] = Vm(self.folder / "vms" / name, files, stored, running, docker)
        if self.floating is None:
            self.floating, self.management = f"port-of-{name}", f"server-of-{name}"
        return self.vms[name]

    def back_up(self, stamp, files=SERVING, store="PGDMP an older store") -> str:
        self.backups.mkdir(exist_ok=True)
        (self.backups / f"store-{stamp}.pgdump").write_text(store)
        for kind, prefix, names in (("probes", "data/", ("probes",)), ("certificates", "etc/", ("letsencrypt",)),
                                    ("keys", "data/", ("jump", "secret-key", "ssh"))):
            with tarfile.open(self.backups / f"{kind}-{stamp}.tar", "w") as archive:
                for name, held in files.items():
                    if name.startswith(prefix) and name.removeprefix(prefix).split("/")[0] in names:
                        member = tarfile.TarInfo(name.removeprefix(prefix))
                        member.size = len(held.encode())
                        archive.addfile(member, io.BytesIO(held.encode()))
        return store

    def sleep(self, seconds):
        self.now += seconds

    def answering(self) -> tuple[str, Vm] | tuple[None, None]:
        name = (self.floating or "").removeprefix("port-of-")
        up = name in self.vms and self.servers.get(f"server-of-{name}") == "ACTIVE"
        return (name, self.vms[name]) if up else (None, None)

    def urlopen(self, asked, timeout=None):
        url = asked if isinstance(asked, str) else asked.full_url
        if url.startswith("https://ghcr.io/"):
            if "/manifests/" in url and "unpublished image" in self.troubles:
                raise urllib.error.HTTPError(url, 404, "not found", {}, None)
            return Answer(b'{"token": "anonymous"}')
        name, vm = self.answering()
        assert url == f"http://{ADDRESS}:8000/api/auth/csrf/"
        if vm is None or not vm.holds("running") or ("silent API" in self.troubles and name == self.made):
            raise urllib.error.URLError("connection refused")
        self.events.append(f"{name} answers")
        return Answer()

    def api(self, url):
        _, vm = self.answering()
        if vm is None or not vm.holds("running") or "silent platform" in self.troubles:
            raise requests.ConnectionError("connection refused")
        slots = [{"slot": 1, "wargame": "w1", "allocation": self.held}, {"slot": 2, "wargame": "w2", "allocation": None}]
        signed_out = url.endswith("/login/") and "another password" in self.troubles
        return SimpleNamespace(status_code=400 if signed_out else 200, content=b"", json=lambda: {"slots": slots})

    def run(self, argv, input=None, capture_output=False, env=None, text=False, timeout=None):
        self.commands.append(" ".join(map(str, argv)))
        tool = Path(argv[0]).name
        if tool == "ssh":
            return self.ssh(argv[-2], argv[-1], input)
        if tool == "backup":
            return self.bin_backup(argv, env)
        code, said, wrong = 0, "", ""
        if tool == "openstack":
            said = self.openstack(list(argv[1:]))
            code, said, wrong = (0, said, "") if said is not None else (1, "", "504 Gateway Time-out")
            if isinstance(said, HeatSaid):
                code, wrong = 1, "\n Stack CREATE_FAILED \n"
        elif tool == "git":
            code, said = self.git(argv)
        elif tool == "scp":
            _, vm = self.answering()
            (vm.root / argv[-1].split(":", 1)[1].lstrip("/")).write_bytes(Path(argv[-2]).read_bytes())
        elif tool == "ssh-keygen":
            self.write(Path(argv[-1]).relative_to(self.folder), "-----BEGIN OPENSSH PRIVATE KEY-----\na first key\n")
        else:
            assert str(argv[1]).endswith("bin/facts"), argv
        return subprocess.CompletedProcess(argv, code, said if text else said.encode(), wrong if text else wrong.encode())

    def git(self, argv) -> tuple[int, str]:
        if argv[1] == "init":
            return 0, ""
        match argv[3:]:
            case ["fetch", *_, "https://github.com/Nekonic/fsl-project-mvp.git", "dev"]:
                return 0, ""
            case ["rev-parse", "FETCH_HEAD^{commit}"]:
                return 0, f"{PUSHED}\n"
            case ["rev-parse", "HEAD"]:
                return 0, f"{UNPUSHED}\n"
            case ["bundle", "create", bundle, "HEAD"]:
                Path(bundle).write_text("what HEAD holds")
                return 0, ""
            case ["diff", "--quiet", source, commit, "--", *paths]:
                assert commit == UNPUSHED
                return int(source == PUSHED and "changed bots" in self.troubles and "bots" in paths), ""
        raise AssertionError(argv)

    def ssh(self, target, command, stdin):
        assert target == f"ubuntu@{ADDRESS}"
        name, vm = self.answering()
        if vm is None or ("ssh refused" in self.troubles and name == self.made):
            return subprocess.CompletedProcess([], 255, b"", b"Permission denied (publickey)")
        if "hangs" in self.troubles and name == self.made and "openstack-password" in command:
            (self.folder / "hanging").touch()
            time.sleep(120)
        return vm.shell(command, stdin)

    def bin_backup(self, argv, env):
        name, vm = self.answering()
        ways = [shlex.split(env[f"CR_{part}_EXEC"]) for part in ("STORE", "PROBES", "KEYS", "CERTIFICATES")]
        assert {(way[0], way[-2]) for way in ways} == {("ssh", f"ubuntu@{ADDRESS}")}, ways
        for way in ways[1:3]:
            assert vm.shell(way[-1], b"echo reached").stdout == b"reached\n", "the platform may be stopped by now"
        self.events.append(f"{name} backed up while it {'writes' if vm.holds('running') else 'is quiet'}")
        if "failed backup" in self.troubles:
            return subprocess.CompletedProcess(argv, 1, "", "backup: no snapshot")
        if "empty store" in self.troubles:
            return subprocess.CompletedProcess(argv, 0, "no backup kept: the store holds no round data\n", "")
        self.back_up("20261222T120000+0900", vm.files(), f"PGDMP the store of {name}")
        return subprocess.CompletedProcess(argv, 0, f"{self.backups}/store-20261222T120000+0900.pgdump\n", "")

    def openstack(self, argv) -> str | None:
        match argv:
            case ["stack", "show", name, *_]:
                return self.stacks.get(name)
            case ["stack", "output", "show", name, "address", *_]:
                return None if "unreadable address" in self.troubles else ADDRESS
            case ["stack", "resource", "show", name, kind, *_]:
                return f"{kind}-of-{name}" if name in self.stacks else None
            case ["stack", "list", "--tags", "cr-range", *_]:
                return "\n".join(name for name in self.stacks if name.startswith("cr-slot"))
            case ["stack", "create", "--wait", "-t", _, *parameters, name]:
                assert {"floating_ip_id=fip-1", f"ref={PUSHED}"} <= set(parameters)
                self.made = name
                self.events.append(f"{name} made")
                stood = self.floating
                vm = self.stand(name, "CREATE_FAILED" if "failed create" in self.troubles else WHOLE, FIRST_BOOT)
                self.floating = stood
                for trouble, flag in (("unfinished boot", "unbooted"), ("failed restore", "unrestorable")):
                    if trouble in self.troubles:
                        vm.write(flag)
                return HeatSaid("2026-12-22 03:00:05Z e-1 [server]: CREATE_IN_PROGRESS  state changed\n"
                                "2026-12-22 03:00:41Z e-2 [server]: CREATE_FAILED  ResourceInError: No valid host was found\n"
                                ) if "failed create" in self.troubles else ""
            case ["stack", "delete", "--yes", "--wait", *names]:
                for name in names:
                    self.events.append(f"{name} deleted")
                    del self.stacks[name]
                    self.vms.pop(name, None)
                    if self.floating == f"port-of-{name}":
                        self.floating = None
                return ""
            case ["network", "show", network, *_]:
                return network
            case ["port", "list", "--server", server, "--name", "cr-platform.mgmt", *_]:
                return "mgmt-1" if self.management == server else ""
            case ["port", "list", "--network", network, *_]:
                owned = [network.replace("network", "server")]
                foreign = ["someone-s-server"] if "foreign server" in self.troubles else []
                return json.dumps([{"ID": server, "Device Owner": "compute:nova"} for server in owned + foreign])
            case ["port", "show", "mgmt-1", *_]:
                return self.management
            case ["port", "show", port, *_]:
                return port
            case ["server", "list", "--name", "^cr-build-", *_]:
                return json.dumps(self.builders)
            case ["server", "list", "--name", "^cr-warm-", *_]:
                return json.dumps([{"ID": server, "Status": status} for server, status in self.booting.items()])
            case ["server", "create", "--image", image, "--flavor", _, "--nic", "none", *_, name]:
                stuck = next((status for trouble, status in (("failed image", "ERROR"), ("slow image", "BUILD"))
                              if trouble in self.troubles), "ACTIVE")
                self.booting[name] = stuck if image == "cr-waf-bake1" else "ACTIVE"
                return name
            case ["server", "delete", "--wait", *servers]:
                self.builders = [one for one in self.builders if one["ID"] not in servers]
                self.booting = {name: status for name, status in self.booting.items() if name not in servers}
                return ""
            case ["server", "show", server, "-f", "value", "-c", column]:
                return {"status": self.servers.get(server, ""), "fault": "No valid host was found", "name": server}[column]
            case ["server", "start", server]:
                self.servers[server] = "ACTIVE"
                return ""
            case ["server", "remove", "port", server, "mgmt-1"]:
                assert self.management == server
                self.management = ""
                if "old VM shut off" in self.troubles:
                    self.servers[server] = "SHUTOFF"
                    for flag in ("running", "brought-up"):
                        (self.vms[server.removeprefix("server-of-")].root / flag).unlink(missing_ok=True)
                return ""
            case ["server", "add", "port", server, "mgmt-1"]:
                if "port add fails" not in self.troubles:
                    self.management = server
                return None if self.troubles & {"port add fails", "port add answers late"} else ""
            case ["floating", "ip", "list", "--floating-ip-address", address, *_]:
                return "" if "address not held" in self.troubles else "fip-1"
            case ["floating", "ip", "unset", "--port", "fip-1"]:
                self.floating = None
                return ""
            case ["floating", "ip", "set", "--port", port, "fip-1"]:
                self.floating = port
                return ""
            case ["keypair", "list", *_]:
                return json.dumps([{"Name": "fsl-claude"}] if self.keypair else [])
            case ["keypair", "show", "--public-key", "fsl-claude"]:
                return self.keypair
            case ["keypair", "create", "--public-key", public, "fsl-claude"]:
                self.keypair = Path(public).read_text()
                return ""
        raise AssertionError(argv)


@pytest.fixture
def world(tmp_path, monkeypatch):
    kept = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGHUP)}
    yield World(tmp_path, monkeypatch)
    for number, handler in kept.items():
        signal.signal(number, handler)


@pytest.mark.parametrize("standing, beside", [("cr-platform", "cr-platform-b"), ("cr-platform-b", "cr-platform")])
def test_a_replace_carries_everything_to_a_new_vm_and_deletes_the_old_one_last(world, standing, beside):
    world.stand(standing)
    (world.folder / "home/.ssh/fsl-platform").unlink()

    world.cloud("up", "--replace")

    assert world.events == [f"{standing} backed up while it is quiet", f"{beside} made", f"{beside} answers",
                            f"{standing} deleted"]
    assert (world.stacks, world.floating, world.management) == ({beside: WHOLE}, f"port-of-{beside}", "")
    new = world.vms[beside]
    started = new.files("started")
    assert {name: started.get(name) for name in CARRIED} == {name: SERVING[name] for name in CARRIED}
    assert started["data/ssh/id_ed25519"] == RANGE_KEY and started["data/probes/w1.json"] == "the recorded probe"
    assert started["opt/cr/openstack-password"] == PASSWORD and started["opt/cr/claude-oauth-token"] == TOKEN
    assert "bots" in new.read("brought-up").splitlines()[-1], "the launcher reads its token only when it starts"
    assert new.mode("opt/cr/openstack-password") == new.mode("opt/cr/claude-oauth-token") == 0o600
    assert new.read("restored").endswith(f"PGDMP the store of {standing}")
    assert new.read("etc/letsencrypt/live/range/fullchain.pem") == "the range's certificate"
    assert new.read("certificate-installed") == "range\n"
    kept = world.folder / "home/.ssh/fsl-platform"
    assert kept.read_text() == RANGE_KEY and kept.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("trouble, said", [
    ("unpublished image", "cr-platform:1+ is not published"),
    ("another keypair", "fsl-claude .* holds another public key"),
    ("both stacks", "both cr-platform and cr-platform-b stand"),
    ("busy stack", "is UPDATE_IN_PROGRESS"),
    ("foreign server", "someone-s-server has a port on stack cr-platform's network"),
    ("unreadable address", "its address output cannot be read"),
    ("failed image", "cr-waf-bake1 did not boot on Nova .No valid host was found"),
    ("slow image", "cr-waf-bake1 did not boot on Nova within"),
    ("silent docker", "cannot tell whether .* holds the platform's store"),
    ("stuck container", "is not running .*dependency failed"),
    ("address not held", "holds no floating IP at"),
    ("failed backup", "no backup, so nothing was deleted"),
    ("failed create", "(?s)stack cr-platform-b was not made.*ResourceInError: No valid host was found$"),
    ("ssh refused", "Permission denied"),
    ("unfinished boot", "first boot did not finish"),
    ("failed restore", "ssh exited 1: toomanyrequests"),
    ("silent API", "did not answer within"),
])
def test_a_replace_that_cannot_finish_leaves_the_old_platform_serving_at_its_address(world, trouble, said):
    old = world.stand()
    world.troubles = {trouble}
    if trouble == "both stacks":
        world.stand("cr-platform-b")
    if trouble == "busy stack":
        world.stacks["cr-platform"] = "UPDATE_IN_PROGRESS"
    if trouble == "another keypair":
        world.keypair = "ssh-ed25519 AAAAtheirs Generated-by-Nova"
    for flag, needed in (("silent", "silent docker"), ("stuck", "stuck container")):
        if trouble == needed:
            old.write(flag)
    before = (dict(world.stacks), world.floating, world.management, world.keypair)

    with pytest.raises(SystemExit, match=said):
        world.cloud("up", "--replace")

    assert (world.stacks, world.floating, world.management) == before[:3]
    assert old.holds("running") and "cr-platform deleted" not in world.events
    assert world.booting == {}, "a role image's server left booting holds the quota"
    assert world.keypair in (before[3], "ssh-ed25519 AAAAmine me@laptop\n")


def saved_image(path, *tags):
    with tarfile.open(path, "w") as archive:
        manifest = json.dumps([{"RepoTags": tags}]).encode()
        member = tarfile.TarInfo("manifest.json")
        member.size = len(manifest)
        archive.addfile(member, io.BytesIO(manifest))
    return path


def test_a_replace_with_an_unpushed_commit_runs_head_and_the_image_built_from_it_under_the_tag_the_vm_reads(world):
    world.stand()
    world.troubles = {"changed bots"}
    image = "ghcr.io/nekonic/cr-bots"

    world.cloud("up", "--replace", "--sideload", f"bots={saved_image(world.folder / 'bots.tar', f'{image}:{UNPUSHED}')}")

    new = world.vms["cr-platform-b"]
    assert new.read("opt/cr/HEAD") == UNPUSHED
    assert new.read("images").splitlines()[-1] == f"tag {image}:{UNPUSHED} {image}:{PUSHED}"
    assert "CR_SIDELOADED=bots" in new.read("opt/cr/openstack.env").splitlines()
    assert new.read("brought-up").splitlines()[-1] == "up -d --force-recreate", "HEAD's compose file may add services"


@pytest.mark.parametrize("given, said", [
    ("platform=mine.tar", "bots: bots openapi differs between 1+ and HEAD"),
    ("bots=both.tar", "holds no single .*/cr-bots:<commit>"),
    ("bots=absent.tar", "does not exist, so nothing was deleted"),
])
def test_a_replace_never_starts_with_an_image_that_was_not_built_from_head(world, given, said):
    old = world.stand()
    world.troubles = {"changed bots"}
    saved_image(world.folder / "mine.tar", f"ghcr.io/nekonic/cr-platform:{UNPUSHED}")
    saved_image(world.folder / "both.tar", *(f"ghcr.io/nekonic/cr-bots:{commit}" for commit in (PUSHED, UNPUSHED)))
    name, _, tarball = given.partition("=")

    with pytest.raises(SystemExit, match=said):
        world.cloud("up", "--replace", "--sideload", f"{name}={world.folder / tarball}")

    assert old.holds("running") and world.events == []


@pytest.mark.parametrize("also, by_hand", [
    ("port add answers late", None),
    ("port add fails", "openstack server add port server-of-cr-platform mgmt-1"),
    ("old VM shut off", None),
])
def test_giving_the_old_platform_its_place_back_goes_on_past_a_step_that_fails(world, also, by_hand):
    old = world.stand()
    world.troubles = {"failed restore", also}

    with pytest.raises(SystemExit) as raised:
        world.cloud("up", "--replace")

    assert (world.stacks, world.floating) == ({"cr-platform": WHOLE}, "port-of-cr-platform") and old.holds("running")
    said = str(raised.value)
    assert (by_hand in said and "ssh exited 1" in said) if by_hand else world.management == "server-of-cr-platform"
    if also == "old VM shut off":
        assert old.read("brought-up").split() == ["up", "-d"], "every container of a rebooted VM is started, not one"


STOPPED_REPLACE = """
import json
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path.cwd().parent))
from tests.test_platform_replace import World

with pytest.MonkeyPatch.context() as patch:
    world = World(Path(sys.argv[1]), patch)
    old = world.stand()
    world.troubles = {"hangs"}
    try:
        world.cloud("up", "--replace")
    finally:
        (world.folder / "left.json").write_text(json.dumps([world.stacks, world.floating, old.holds("running")]))
"""


@pytest.mark.parametrize("stopped_by", ["SIGTERM", "a hung-up terminal"])
def test_a_replace_stopped_from_outside_gives_the_old_platform_its_place_back(tmp_path, stopped_by):
    master, terminal = os.openpty()
    child = subprocess.Popen([sys.executable, "-c", STOPPED_REPLACE, str(tmp_path)], cwd=ROOT / "platform",
                             stdin=terminal, stdout=terminal, stderr=terminal, start_new_session=True,
                             preexec_fn=lambda: ioctl(0, termios.TIOCSCTTY, 0))
    os.close(terminal)

    def read_until(done):
        deadline = time.monotonic() + 60
        while not done() and time.monotonic() < deadline:
            with suppress(OSError):
                if select.select([master], [], [], 0.05)[0]:
                    os.read(master, 1 << 16)

    try:
        read_until(lambda: (tmp_path / "hanging").exists() or child.poll() is not None)
        assert (tmp_path / "hanging").exists(), "the replace never reached the hand-over"
        if stopped_by == "SIGTERM":
            child.send_signal(signal.SIGTERM)
            read_until(lambda: child.poll() is not None)
        else:
            os.close(master)
            master = None
        child.wait(timeout=60)
    finally:
        if child.poll() is None:
            child.kill()
        if master is not None:
            os.close(master)

    assert json.loads((tmp_path / "left.json").read_text()) == [{"cr-platform": WHOLE}, "port-of-cr-platform", True]


NOTHING_STORED = {name: held for name, held in SERVING.items() if name.startswith("opt/")}
KEYS_MADE_ANEW = {"data/jump/ssh_host_ed25519_key": "a jump key made anew", "data/secret-key": "a secret made anew",
                  "data/jump/ssh_host_ed25519_key.pub": "ssh-ed25519 BBBB jump\n"}
MADE_ANEW = {**SERVING, **KEYS_MADE_ANEW, "data/ssh/known_hosts": "10.31.0.9 ssh-ed25519 BBBB\n"}


@pytest.mark.parametrize("standing", [
    None,
    {"status": "CREATE_FAILED", "files": FIRST_BOOT, "stored": False, "running": False},
    {"files": FIRST_BOOT, "stored": False, "running": False, "docker": False},
    {"files": NOTHING_STORED, "stored": False, "running": False},
    {"files": MADE_ANEW},
], ids=["no-stack", "failed-stack", "no-docker", "no-container", "empty-store"])
def test_a_platform_made_where_no_rounds_are_kept_gets_the_newest_backup_that_holds_some_with_its_own_keys(world, standing):
    if standing is not None:
        world.stand(**standing)
        world.troubles = {"empty store"} if standing.get("stored", True) else set()
    world.back_up("20261210T040000+0900", {"data/secret-key": "an older secret"})
    newest = world.back_up("20261219T040000+0900", SERVING, "PGDMP the newest store with rounds")
    world.back_up("20261220T040000+0900", SERVING, "not an archive")

    world.cloud("up", "--replace")

    [(name, new)] = world.vms.items()
    started = new.files("started")
    assert new.read("restored").endswith(newest) and world.stacks == {name: WHOLE}
    ranges = MADE_ANEW if standing and standing["files"] is MADE_ANEW else SERVING
    assert {held: started.get(held) for held in CARRIED} == {
        **{held: SERVING[held] for held in CARRIED}, "data/ssh/known_hosts": ranges["data/ssh/known_hosts"]}
    assert started["data/probes/w1.json"] == "the recorded probe" and started["opt/cr/openstack-password"] == PASSWORD


def test_the_first_up_of_a_project_makes_the_vm_its_keypair_and_a_range_key_and_starts_an_empty_store(world, capsys):
    (world.folder / "home/.ssh/fsl-platform").unlink()

    world.cloud("up")

    [new] = world.vms.values()
    assert world.keypair == "ssh-ed25519 AAAAmine me@laptop\n"
    assert "a first key" in new.files("started")["data/ssh/id_ed25519"] and not new.holds("restored")
    assert "starts with an empty store" in capsys.readouterr().out


@pytest.mark.parametrize("slots", [{}, {"data/ssh/known_hosts": "10.31.0.9 ssh-ed25519 BBBB\n"}], ids=["no slot known", "slots known"])
def test_an_up_whose_hand_over_broke_before_its_store_was_in_place_is_finished_by_the_next_up(world, slots):
    vm = world.stand(files={**FIRST_BOOT, **KEYS_MADE_ANEW, **slots})
    world.troubles = {"empty store"}
    newest = world.back_up("20261219T040000+0900", SERVING, "PGDMP the store backed up before the replace")
    vm.write("unrestorable")
    with pytest.raises(SystemExit, match="ssh exited 1"):
        world.cloud("up")
    (vm.root / "unrestorable").unlink()

    world.cloud("up")

    started = vm.files("started")
    assert vm.read("restored").endswith(newest) and started["opt/cr/openstack-password"] == PASSWORD
    assert {held: started.get(held) for held in CARRIED} == {**{held: SERVING[held] for held in CARRIED}, **slots}


def test_a_hand_over_done_again_on_a_vm_that_holds_rounds_leaves_its_store_alone(world):
    vm = world.stand(files={**SERVING, "opt/cr/openstack-password": ""})
    world.back_up("20261219T040000+0900")

    world.cloud("up")

    assert not vm.holds("restored") and vm.files("started")["opt/cr/openstack-password"] == PASSWORD


def test_a_plain_up_recreates_a_standing_platform_only_for_range_settings_cloud_yaml_changed(world):
    vm = world.stand(files={**SERVING, "opt/cr/openstack.env": OPENSTACK_ENV + "CR_SIDELOADED=bots\n"})

    world.cloud("up")
    left_alone = vm.holds("started")
    world.settings(images={"kali": "cr-kali-bake1", "waf": "cr-waf-bake13", "infra": "cr-infra-bake1"})
    world.cloud("up")

    assert not left_alone
    assert sorted(vm.files("started")["opt/cr/openstack.env"].splitlines()) == sorted(
        (OPENSTACK_ENV.replace("cr-waf-bake1", "cr-waf-bake13") + "CR_SIDELOADED=bots\n").splitlines())
    assert vm.mode("opt/cr/openstack.env") == 0o600 and world.events[-1] == "cr-platform answers"


def test_a_refresh_moves_the_standing_vm_to_the_ref_and_keeps_every_setting_and_file_it_does_not_own(world):
    vm = world.stand()
    document = yaml.safe_load((world.folder / "cloud.yaml").read_text())
    document["platform"].update(public_url="https://range.example.org", jump_host="direct.example.org")
    world.write("cloud.yaml", yaml.safe_dump(document))
    before = vm.files()

    world.cloud("up", "--refresh")

    after = vm.files()
    changed = {"opt/cr/HEAD", "opt/cr/.env", "opt/cr/openstack.env", "root/.secrets/cloudflare.ini"}
    assert {name for name in before | after if before.get(name) != after.get(name)
            and not name.startswith(("started/", "brought-up"))} == changed
    assert sorted(after["opt/cr/.env"].splitlines()) == [
        "CR_BOT_RUNS_MAX=5", f"CR_IMAGE_TAG={PUSHED}", "CR_JUMP_HOST=direct.example.org", "CR_LOG_LEVEL=info",
        "CR_PUBLIC_URL=https://range.example.org", "CR_TRUSTED_PROXIES="]
    assert after["opt/cr/openstack.env"] == (
        f"{OPENSTACK_ENV}CR_TURNSTILE_SITE_KEY=site-key\nCR_TURNSTILE_SECRET={TURNSTILE_SECRET}\n")
    assert after["root/.secrets/cloudflare.ini"] == f"dns_cloudflare_api_token = {DNS_TOKEN}\n"
    assert vm.mode("root/.secrets") == 0o700 and vm.mode("root/.secrets/cloudflare.ini") == 0o600
    recreated, rest = after["brought-up"].splitlines()
    assert {"platform", "bots", "collector"} <= set(recreated.split()) and "--remove-orphans" in rest
    assert after["started/opt/cr/HEAD"] == PUSHED and world.stacks == {"cr-platform": WHOLE}


@pytest.mark.parametrize("trouble, said", [
    ("unpublished image", "is not published.*left as it was|left as it was.*is not published"),
    ("unpullable", "docker pull exited 1: toomanyrequests; the platform was left as it was"),
    ("uncomposable", "docker compose pull exited 1.*were put back at 2+"),
    ("no key file", "would close public sign-up"),
    ("half a key file", "would close public sign-up"),
    ("no hand-over", "never took its hand-over"),
])
def test_a_refresh_that_cannot_finish_changes_nothing_on_the_vm(world, trouble, said):
    vm = world.stand(files={**SERVING, "opt/cr/openstack.env": OPENSTACK_ENV + "CR_TURNSTILE_SITE_KEY=held-site\n"
                                                                                "CR_TURNSTILE_SECRET=held-secret\n"})
    world.troubles = {trouble}
    if trouble.startswith("un"):
        vm.write(trouble.replace(" ", "-"))
    if trouble == "no key file":
        (world.folder / "work/turnstile.txt").unlink()
    if trouble == "half a key file":
        world.write("work/turnstile.txt", "site=site-key\n")
    if trouble == "no hand-over":
        vm.write("opt/cr/openstack-password")
    (world.folder / "work/cloudflare-dns-token").unlink()
    before = vm.files()

    with pytest.raises(SystemExit, match=f"(?s){said}"):
        world.cloud("up", "--refresh")

    after = vm.files()
    after["opt/cr/.env"] = "".join(sorted(after["opt/cr/.env"].splitlines(True)))
    assert after == {**before, "opt/cr/.env": "".join(sorted(before["opt/cr/.env"].splitlines(True)))}


DEPLOYS = [("up", "--refresh"), ("up", "--replace"), ("down",)]


@pytest.mark.parametrize("deploy", DEPLOYS, ids=" ".join)
@pytest.mark.parametrize("trouble, said", [("", "slot 1, w1, allocation 7$"), ("another password", "not known.*CR_ADMIN_PASSWORD")])
def test_a_deploy_that_would_cut_a_learner_off_changes_nothing_and_names_the_range_until_told_to_go_on(
        world, deploy, trouble, said):
    vm = world.stand()
    world.held, world.troubles = 7, {trouble}
    before = vm.files()

    with pytest.raises(SystemExit, match=f"(?s)held or may be, so nothing was changed.*{said}"):
        world.cloud(*deploy)

    assert vm.files() == before and world.stacks == {"cr-platform": WHOLE}
    world.cloud(*deploy, "--interrupt")
    assert vm.files() != before


def test_a_replace_goes_on_when_the_platform_does_not_answer_since_that_is_when_it_is_needed(world, capsys):
    world.stand()
    world.held, world.troubles = 7, {"silent platform"}

    world.cloud("up", "--replace")

    assert world.stacks == {"cr-platform-b": WHOLE}
    assert "does not say which ranges are held" in capsys.readouterr().out


def test_no_secret_a_deploy_carries_is_printed_or_put_in_a_command_line(world, capsys):
    world.stand()

    world.cloud("up", "--replace")
    world.cloud("up", "--refresh")

    said = "".join(capsys.readouterr()) + "\n".join(world.commands)
    assert [secret for secret in (PASSWORD, TOKEN, SESSION_SECRET, "jump-key-placeholder", "range-key-placeholder",
                                  TURNSTILE_SECRET, DNS_TOKEN) if secret in said] == []


SLOTS = ("cr-slot-1", "cr-slot-2")


def test_a_down_backs_the_store_up_and_then_removes_every_stack_and_builder_of_this_project_alone(world):
    world.stand()
    world.builders = [
        {"ID": "ours", "Properties": {"cr_image": "cr-waf-bake2"}, "Networks": {"network-of-cr-platform": ["10.20.0.9"]}},
        {"ID": "named-alike", "Properties": {}, "Networks": {"network-of-cr-platform": ["10.20.0.8"]}},
        {"ID": "of-another-platform", "Properties": {"cr_image": "cr-waf-bake2"}, "Networks": {"other": ["10.40.0.9"]}}]

    world.cloud("down")

    assert world.events == ["cr-platform backed up while it writes", "cr-platform answers", "cr-platform deleted"]
    assert world.stacks == {} and [one["ID"] for one in world.builders] == ["named-alike", "of-another-platform"]


@pytest.mark.parametrize("standing", [{"status": "DELETE_FAILED"}, {"stored": False, "running": False}],
                         ids=["failed-stack", "nothing-stored"])
def test_a_down_with_no_platform_to_ask_removes_the_slot_stacks_itself(world, standing):
    world.stand(**standing)
    world.stacks |= dict.fromkeys(SLOTS, WHOLE)

    world.cloud("down")

    assert world.stacks == {} and world.events == [*(f"{slot} deleted" for slot in SLOTS), "cr-platform deleted"]


@pytest.mark.parametrize("trouble, said", [
    ("foreign server", "someone-s-server has a port on stack cr-platform's network"),
    ("unreadable address", "so nothing was deleted"),
    ("silent docker", "cannot tell whether .* holds the platform's store"),
    ("stuck container", "is not running .*dependency failed"),
    ("failed backup", "no backup, so nothing was deleted"),
    ("busy stack", "is DELETE_IN_PROGRESS"),
])
def test_a_down_that_cannot_keep_the_store_deletes_nothing(world, trouble, said):
    vm = world.stand()
    world.stacks |= dict.fromkeys(SLOTS, WHOLE)
    world.troubles = {trouble}
    if trouble in ("silent docker", "stuck container"):
        vm.write(trouble.split()[0])
    if trouble == "busy stack":
        world.stacks["cr-platform"] = "DELETE_IN_PROGRESS"
    before = dict(world.stacks)

    with pytest.raises(SystemExit, match=said):
        world.cloud("down")

    assert world.stacks == before and not [event for event in world.events if "deleted" in event]
