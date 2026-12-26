import importlib.util
import itertools
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
import yaml

from bots import tools
from sandbox import cloud_config

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "bin/cloud"
UNCHECKED = {"number": 1, "check_result": None}
FAILED = {"number": 1, "check_result": {"state": "failed", "lines": []}}
PASSED = {"number": 1, "check_result": {"state": "passed", "lines": []}}
PASSED_BY_THE_IMPORT = {"number": 1, "check_result": {"passed_by": "import"}}
EXAMPLES = {name: json.loads((ROOT / f"wargames/{name}/wargame.json").read_text()) for name in ("w1", "w2")}
IMAGES = {"i-kali": "cr-kali-bake1", "i-waf": "cr-waf-bake1", "i-infra": "cr-infra-bake1",
          **{document["document"]["image"]: f"{name}-of-our-cloud" for name, document in EXAMPLES.items()}}
PUSHED, OLDER, OLDEST = "1" * 40, "2" * 40, "3" * 40
FIXED, FLOATING = "10.20.0.9", "203.0.113.7"
PASSWORD, SESSION = "openstack-password-placeholder", "session-key-placeholder"


@pytest.fixture(scope="module")
def operations():
    return tools.operation_entries(tools.contract())


@pytest.fixture
def world(operations, tmp_path, monkeypatch):
    return World(operations, tmp_path, monkeypatch)


@pytest.fixture
def command(world):
    return world.module


class World:
    def __init__(self, operations, folder, patch):
        self.root, self.operations, self.troubles = folder / "cr", operations, set()
        self.commands, self.stdin, self.events, self.booting = [], [], [], {}
        self.images, self.commits, self.unpublished = dict(IMAGES), [PUSHED, OLDER, OLDEST], set()
        self.serving, self.rounds, self.owed, self.fits = None, False, "", {"RAM": 7.75, "vCPU": 2, "disk": 38.7}
        self.system, self.cached = "ubuntu 24.04 x86_64", ()
        self.api = Stored(operations)
        for name, document in EXAMPLES.items():
            self.write(f"wargames/{name}/wargame.json", json.dumps(document))
        self.settings()
        entry = {"auth": {"auth_url": "http://10.10.10.10:5000", "username": "fsl-range", "password": PASSWORD,
                          "project_name": "fsl-range", "user_domain_name": "Default"}, "region_name": "RegionOne"}
        (folder / ".config/openstack").mkdir(parents=True)
        (folder / ".config/openstack/clouds.yaml").write_text(yaml.safe_dump({"clouds": {"fsl-range": entry}}))
        for name, value in {"HOME": str(folder), "OS_CLOUD": "", "OS_CLIENT_CONFIG_FILE": "", "OS_AUTH_URL": "elsewhere"}.items():
            patch.setenv(name, value)
        clock = SimpleNamespace(**{**vars(time), "sleep": lambda seconds: None, "monotonic": itertools.count().__next__})
        with pytest.MonkeyPatch.context() as loading:
            loading.setitem(sys.modules, "time", clock)
            loader = SourceFileLoader("cr_cloud_command", str(COMMAND))
            self.module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
            loader.exec_module(self.module)
        (folder / "instance-id").write_text("srv-1\n")
        self.module.ROOT = self.module.CHECKOUT = self.root
        self.module.INSTANCE = folder / "instance-id"
        self.module.system, self.module.size = lambda: self.system, lambda: self.fits
        self.module.shutil = SimpleNamespace(which=lambda name: name)
        self.module.subprocess = SimpleNamespace(run=self.run, CompletedProcess=subprocess.CompletedProcess)
        patch.setattr(urllib.request, "urlopen", self.urlopen)
        patch.setattr(self.module.rest, "request", self.request)

    def write(self, name, held):
        (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        (self.root / name).write_text(held)

    def read(self, name):
        return (self.root / name).read_text()

    def settings(self, **platform):
        document = yaml.safe_load(cloud_config.EXAMPLE.read_text())
        document["platform"].update({"site_domain": "range.example.org", **platform})
        self.write("deploy/openstack/cloud.yaml", yaml.safe_dump(document))

    def files(self):
        return {name: self.read(name) for name in (".env", "openstack.env") if (self.root / name).exists()}

    def up(self, *more):
        self.commands.clear()
        self.events.clear()
        self.module.main(["up", *more])

    def urlopen(self, asked, timeout=None):
        url = asked if isinstance(asked, str) else asked.full_url
        if "/manifests/" in url and url.rpartition("/")[2] in self.unpublished:
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)
        return Answer()

    def request(self, client, operation, body=None, **named):
        assert (client.base_url, client.headers["Host"]) == (f"http://{FIXED}:8000", "localhost")
        if self.serving is None or "silent" in self.troubles:
            raise requests.ConnectionError("connection refused")
        if operation == "auth_csrf":
            return SimpleNamespace(status_code=200, content=b"{}")
        assert client.cookies.get("cr_session") == SESSION
        status, said = self.api.operation(operation, body, **named)
        return SimpleNamespace(status_code=status, content=json.dumps(said).encode())

    def run(self, argv, input=None, capture_output=False):
        self.commands.append(" ".join(argv))
        self.stdin.append(input or b"")
        code, said, wrong = 0, "", ""
        match argv:
            case ["ip", "-j", "route", "get", _]:
                said = json.dumps([{"dst": "1.1.1.1", "dev": "ens3", "prefsrc": FIXED}])
            case ["ip", "-j", "link", "show", "ens3"]:
                said = json.dumps([{"ifname": "ens3", "mtu": 1442}])
            case ["git", "-C", _, "rev-list", _, "HEAD"]:
                said = "\n".join(self.commits)
            case ["openstack", *asked]:
                code, said, wrong = self.openstack(asked)
            case ["sudo", "sh", script, "1442", "10.31.0.0/24"]:
                assert script == f"{self.root}/deploy/host/setup.sh" and input == PASSWORD.encode()
                self.events.append("host set up")
            case ["sudo", "docker", "inspect", *_]:
                code, said = (0, "true\n") if self.serving else (1, "")
            case ["sudo", "docker", "exec", "-u", "cr", "cr-platform", *_]:
                code, said, wrong = (1, "", "no staff") if "no session" in self.troubles else (0, f"{SESSION}\n", "")
            case ["sudo", "env", *more] if f"{self.root}/bin/backup" in more:
                code, said, wrong = self.backup(more)
            case ["sudo", "systemctl", "disable", "cr-platform.service"]:
                self.events.append("disabled at boot")
            case ["sudo", *more] if "--dry-run" in more:
                assert more[-5:] == ["up", "-d", "--no-build", "--dry-run", "platform"]
                state = "Running" if self.serving == self.files() else "Recreate"
                wrong = f" DRY-RUN MODE -  Container cr-platform  {state}\n"
            case ["sudo", *more]:
                code, wrong = self.compose(more[more.index("-f") + 2:])
            case _:
                raise AssertionError(argv)
        return subprocess.CompletedProcess(argv, code, said.encode(), wrong.encode())

    def compose(self, asked):
        match asked:
            case ["pull", "--quiet"]:
                self.events.append("pulled")
                if "unpullable" in self.troubles:
                    return 1, "toomanyrequests"
            case ["up", "-d", "--wait", "postgres"]:
                pass
            case ["stop", "platform"]:
                self.events.append("platform stopped")
                self.serving = None
            case ["up", "-d", "--remove-orphans"]:
                if "unhealthy" in self.troubles:
                    return 1, "dependency failed to start: container cr-elasticsearch is unhealthy"
                if self.serving != self.files():
                    self.serving = self.files()
                    self.events.append("platform started")
            case ["down", "--remove-orphans"]:
                self.events.append("containers removed")
                self.serving = None
            case _:
                raise AssertionError(asked)
        return 0, ""

    def backup(self, asked):
        assert "CR_CERTIFICATES_EXEC=bash -s" in asked
        match asked[asked.index(f"{self.root}/bin/backup") + 1:]:
            case ["--owed"]:
                return 0, self.owed and f"{self.owed}\n", ""
            case ["--restore", archive]:
                assert archive == self.owed and f"CR_IMAGE_TAG={PUSHED}" in asked, "the data service runs that image"
                assert self.serving is None, "an empty platform would answer with the first account's password"
                self.events.append("restored")
                if "broken archive" in self.troubles:
                    return 1, "", "backup: it was not restored"
                self.owed = ""
                return 0, f"restored {archive}\n", ""
            case ["--keep", "1"]:
                self.events.append("backed up")
                return (1, "", "backup: no snapshot") if "failed backup" in self.troubles else (0, "backups/store\n", "")
        raise AssertionError(asked)

    def openstack(self, asked):
        assert os.environ["OS_CLOUD"] == "fsl-range" and "OS_AUTH_URL" not in os.environ
        match asked:
            case ["server", "show", "srv-1", *_]:
                if "another project" in self.troubles:
                    return 1, "", "No server with a name or ID of 'srv-1' exists."
                return 0, json.dumps({"project_id": "p-1", "addresses": {
                    "cr-mgmt": ["10.31.0.5"], "dba": [FIXED, FLOATING]}}), ""
            case ["image", "list", "--status", "active", "-f", "json"]:
                return 0, json.dumps([{"ID": ident, "Name": name, "Status": "active"}
                                      for ident, name in self.images.items()]), ""
            case ["server", "list", "--name", "^cr-warm-", *_]:
                return 0, json.dumps([{"ID": one, "Status": status} for one, status in self.booting.items()]), ""
            case ["server", "list", "--status", "ACTIVE", *_]:
                return 0, json.dumps([{"Image": image} for image in self.cached]), ""
            case ["server", "create", "--image", image, "--flavor", _, "--nic", "none", *_, name]:
                stuck = {"failed image": "ERROR", "slow image": "BUILD"}
                self.booting[name] = next((status for trouble, status in stuck.items() if trouble in self.troubles
                                           and image == "cr-waf-bake1"), "ACTIVE")
                self.events.append(f"{image} booted")
                return 0, f"{name}\n", ""
            case ["server", "delete", "--wait", *names]:
                self.booting = {name: status for name, status in self.booting.items() if name not in names}
                return 0, "", ""
            case ["server", "show", _, "-f", "value", "-c", "fault"]:
                return 0, "No valid host was found", ""
        raise AssertionError(asked)


class Answer:
    def __enter__(self):
        return self

    def __exit__(self, *raised):
        return None

    def read(self):
        return b'{"token": "anonymous"}'


class Stored:
    def __init__(self, operations, wargames=(), *troubles):
        self.operations, self.troubles, self.held = operations, set(troubles), None
        self.wargames = {one["id"]: {"version": None, "passed_version": None, **one} for one in wargames}
        self.changes, self.given, self.imports, self.running = [], [], 0, set()
        self.fabric = self.pool = "none"
        self.leftovers, self.kept_ready, self.building = ["srv-of-an-earlier-range"], 1, 2

    def operation(self, name, body=None, **named):
        method, _, operation = self.operations[name]
        assert set(named) <= {one["name"] for one in operation.get("parameters", ())}
        if method != "get":
            self.changes.append(" ".join([name, *(str(value) for value in named.values() if value)]))
        return getattr(self, name)(body, **named)

    def refused(self, status, code):
        return status, {"errors": [{"path": "", "code": code, "detail": ""}]}

    def staff_wargames(self, body, include_deleted=False):
        return 200, [one for one in self.wargames.values() if include_deleted or not one.get("deleted")]

    def staff_wargame_import(self, body, into=None):
        self.imports += 1
        self.given.append(body)
        name = into or f"w{len(self.wargames) + 1 + ('another number' in self.troubles)}"
        cut = self.imports == 2 and self.troubles & {"import refused", "answer lost"}
        if not cut or "answer lost" in self.troubles:
            self.wargames[name] = {"id": name, "version": UNCHECKED, "passed_version": None}
        return self.refused(0, "unreachable") if cut else (201, {"id": name})

    def staff_wargame_delete(self, body, wargame_id):
        if "delete refused" in self.troubles:
            return self.refused(0, "unreachable")
        return (204, {}) if self.wargames.pop(wargame_id, None) else self.refused(404, "not_found")

    def staff_fabric_build(self, body):
        if "fabric drifted" in self.troubles:
            return self.refused(503, "range_drifted")
        self.fabric = "built"
        return 200, {"present": [], "clean": True}

    def staff_fabric_remove(self, body):
        assert self.pool == "none", "a slot VM's control port stands on the fabric's network until Heat has deleted it"
        self.fabric = "none"
        return 200, {"removed": []}

    def staff_leftovers_remove(self, body):
        removed, self.leftovers = self.leftovers, []
        return 200, {"removed": [{"kind": "server", "id": one} for one in removed]}

    def staff_wargame_check(self, body, wargame_id):
        assert self.fabric == "built" and not self.leftovers, "a check builds a range of its own"
        if "check running" in self.troubles:
            return self.refused(409, "check_running")
        return 202, {"wargame": wargame_id, "version": 1, "allocation": 7}

    def staff_wargame_check_progress(self, body, wargame_id):
        if wargame_id not in self.running:
            self.running.add(wargame_id)
            return 200, {"wargame": wargame_id, "version": 1, "state": "running", "lines": []}
        ended = "failed" if "check failed" in self.troubles else "passed"
        self.wargames[wargame_id]["passed_version"] = 1 if ended == "passed" else None
        return 200, {"wargame": wargame_id, "version": 1, "state": ended, "lines": [
            {"code": "judge_file", "subject": "reset", "passed": ended == "passed", "detail": "app 755"}]}

    def staff_pool_fill(self, body):
        assert all(one["passed_version"] for one in self.wargames.values()), "the pool builds only a passed version"
        self.pool = "building"
        return 200, {"slots": [{"slot": 1}, {"slot": 2}]}

    def staff_range_places(self, body):
        return 200, {"kept_ready": self.kept_ready}

    def staff_range(self, body):
        self.building -= 1
        if "slot failed" in self.troubles:
            states = ("idle", "failed")
        else:
            states = ("idle", "running") if self.building > 0 else ("idle", "idle")
            self.pool = "standing" if states == ("idle", "idle") else self.pool
        return 200, {"slots": [{"slot": number, "wargame": "w1", "allocation": self.held if number == 1 else None,
                                "refill": {"state": state, "reason": "the stack failed"}}
                               for number, state in enumerate(states, start=1)]}

    def staff_pool_empty(self, body):
        if "pool refused" in self.troubles:
            return self.refused(503, "range_unavailable")
        self.pool = "deleting"
        return 200, {"removed": []}

    def staff_pool(self, body):
        servers = [{"host": "cr-slot-1", "status": "DELETING"}] if self.building else []
        self.building = 0
        self.pool = "deleting" if servers else "none"
        return 200, {"slots": [{"slot": 1, "servers": servers}]}


FIRST_UP = ["host set up", "pulled", "platform started", *(f"{IMAGES[one]} booted" for one in ("i-infra", "i-kali", "i-waf"))]


def test_up_on_a_new_vm_starts_the_platform_imports_the_examples_checks_them_and_fills_the_pool(world, capsys):
    world.up()

    assert world.events == FIRST_UP and world.booting == {}
    assert {(world.root / name).stat().st_mode & 0o777 for name in world.files()} == {0o600}
    assert {name: one["passed_version"] for name, one in world.api.wargames.items()} == {"w1": 1, "w2": 1}
    assert (world.api.fabric, world.api.leftovers, world.api.pool) == ("built", [], "standing")
    said = capsys.readouterr().out
    assert said.endswith(f"the platform is at http://{FLOATING}:8000/\n") and "Turnstile is off" in said
    assert "nothing reads" not in said


def test_every_setting_up_writes_comes_from_cloud_yaml_the_vm_or_openstack_and_a_line_written_by_hand_stays(world, capsys):
    world.settings(public_url="https://range.example.org", trusted_proxies=["192.0.2.10"])
    world.write(".env", f"CR_IMAGE_TAG={OLDER}\nCR_LOG_LEVEL=info\n")
    world.write("openstack.env", "CR_SITE_DOMAIN=old.example.org\nCR_TURNSTILE_SITE_KEY=site\nCR_TURNSTILE_SECRET=secret\n")

    world.up()

    assert world.read(".env").splitlines() == [
        "CR_LOG_LEVEL=info", f"CR_PUBLISH={FIXED}", "CR_SYSLOG_PUBLISH=0.0.0.0",
        "CR_PUBLIC_URL=https://range.example.org", "CR_TRUSTED_PROXIES=192.0.2.10/32", "CR_BOT_RUNS_MAX=5",
        f"CR_IMAGE_TAG={PUSHED}"]
    written = dict(line.split("=", 1) for line in world.read("openstack.env").splitlines())
    assert (written["CR_TURNSTILE_SITE_KEY"], written["CR_TURNSTILE_SECRET"]) == ("site", "secret")
    assert (written["CR_OPENSTACK_PLATFORM"], written["CR_OPENSTACK_PROJECT"], written["CR_SITE_DOMAIN"]) == (
        "srv-1", "p-1", "range.example.org")
    assert FLOATING in written["DJANGO_ALLOWED_HOSTS"].split(",")
    assert "Turnstile is off" not in capsys.readouterr().out


def test_a_second_up_that_changes_nothing_restarts_nothing_and_asks_no_one_to_return_a_range(world):
    world.up()
    before, files = world.serving, world.files()
    world.api.held, world.cached = 7, tuple(IMAGES.values())

    world.up()

    assert world.events == ["host set up"] and world.serving is before and world.files() == files
    world.write(".env", "".join(sorted(world.read(".env").splitlines(True))))
    shuffled = world.files()
    world.serving = shuffled
    world.up()
    assert world.files() == shuffled, "the same lines in another order are the same settings"


@pytest.mark.parametrize("change", ["the version", "the site domain", "the range count"])
def test_an_up_that_restarts_the_platform_names_the_held_range_and_changes_nothing_until_told_to_go_on(world, change):
    world.up()
    world.api.held, before = 7, world.files()
    if change == "the version":
        world.commits = ["4" * 40, *world.commits]
    else:
        document = yaml.safe_load(world.read("deploy/openstack/cloud.yaml"))
        document["platform"]["site_domain"] = "sites.example.org" if change == "the site domain" else "range.example.org"
        document["compute"]["max_ranges"] = 3 if change == "the range count" else 0
        world.write("deploy/openstack/cloud.yaml", yaml.safe_dump(document))

    with pytest.raises(SystemExit, match="(?s)so nothing was changed.*slot 1, w1, allocation 7$"):
        world.up()
    assert world.events == [] and world.files() == before

    world.up("--interrupt")
    assert "platform started" in world.events and world.files() != before


def test_an_up_cut_before_the_platform_restarted_still_asks_for_the_ranges_opened_since(world):
    world.up()
    before, world.commits, world.troubles = world.serving, ["4" * 40, *world.commits], {"unhealthy"}
    with pytest.raises(SystemExit, match="cr-elasticsearch is unhealthy"):
        world.up()
    world.troubles, world.api.held = set(), 7

    with pytest.raises(SystemExit, match="(?s)so nothing was changed.*slot 1, w1, allocation 7$"):
        world.up()
    assert world.serving is before and world.events == []


def test_only_a_role_image_no_server_runs_is_booted_once_what_an_earlier_run_left_is_removed(world):
    world.cached = ("cr-kali-bake1", "cr-infra-bake1")
    world.troubles = {"failed image"}

    with pytest.raises(SystemExit, match="cr-waf-bake1 did not boot"):
        world.up()

    assert [event for event in world.events if event.endswith("booted")] == ["cr-waf-bake1 booted"]
    assert world.api.leftovers == [], "a builder a failed bake left holds the quota the boot needs"


def test_a_sign_in_that_fails_leaves_the_held_ranges_unknown_and_a_silent_platform_holds_none(world, capsys):
    world.up()
    world.commits, world.troubles = [OLDER, OLDEST], {"no session"}
    with pytest.raises(SystemExit, match="(?s)held or may be.*is not known.*no staff"):
        world.up()
    assert world.events == []

    world.troubles = {"silent"}
    world.module.API_WAIT = 2
    with pytest.raises(SystemExit, match="an answer of http://10.20.0.9:8000 did not happen"):
        world.up()
    assert "platform started" in world.events and "no range is taken to be held" in capsys.readouterr().out


def test_a_backup_is_restored_into_an_empty_store_before_the_platform_answers_at_its_address(world):
    world.owed = f"{world.root}/backups/store-20261222T120000+0900.pgdump"
    world.troubles = {"broken archive"}

    with pytest.raises(SystemExit, match="was not restored"):
        world.up()
    assert world.serving is None and world.files() == {}
    world.troubles = set()
    world.up()
    assert world.events[:5] == ["host set up", "pulled", "platform stopped", "restored", "platform started"]


REFUSED = {
    "no site domain": "platform.site_domain in cloud.yaml is empty, so nothing was changed",
    "no entry": "has no entry fsl-range, so nothing was changed",
    "no cloud.yaml": "cloud.yaml does not exist; cp .*cloud.example.yaml",
    "another folder": "the platform VM's services read .*elsewhere; clone it there",
    "another system": "runs debian 13 x86_64, and the platform runs on ubuntu 24.04 x86_64",
    "small": "has 3.8 GB of RAM, 2 vCPU and a disk of 29 GB; the platform needs 8 GB, 2 vCPU and 40 GB",
    "another project": "is not a VM of the project .*No server with a name",
    "mgmt on this network": "network.mgmt in cloud.yaml, 10.20.0.0/24, is this VM's own network",
    "unpublished": f"(?s)cr-platform:1+ is not published.*git checkout --detach {OLDEST} takes the newest",
    "no waf image": "waf: no active image cr-waf-bake1; uv run bin/bake deploy/roles/waf makes one",
}


@pytest.mark.parametrize("trouble", REFUSED)
def test_what_is_wrong_is_refused_in_one_line_before_anything_changes(world, trouble):
    document = yaml.safe_load(world.read("deploy/openstack/cloud.yaml"))
    match trouble:
        case "no site domain":
            document["platform"]["site_domain"] = ""
        case "no entry":
            (world.root.parent / ".config/openstack/clouds.yaml").write_text("clouds: {}\n")
        case "another folder":
            world.module.CHECKOUT = Path("/elsewhere")
        case "another system":
            world.system = "debian 13 x86_64"
        case "small":
            world.fits = {"RAM": 3.8, "vCPU": 2, "disk": 29}
        case "mgmt on this network":
            document["network"]["mgmt"] = "10.20.0.0/24"
        case "unpublished":
            world.unpublished = {PUSHED, OLDER}
        case "no waf image":
            del world.images["i-waf"]
    world.write("deploy/openstack/cloud.yaml", yaml.safe_dump(document))
    if trouble == "no cloud.yaml":
        (world.root / "deploy/openstack/cloud.yaml").unlink()
    world.troubles = {trouble}

    with pytest.raises(SystemExit, match=REFUSED[trouble]):
        world.up()

    assert world.events == [] and world.files() == {}


def test_a_pull_that_fails_leaves_the_platform_and_its_settings_as_they_were(world):
    world.up()
    before, world.commits, world.troubles = world.serving, [OLDER, OLDEST], {"unpullable"}

    with pytest.raises(SystemExit, match="toomanyrequests"):
        world.up()

    assert world.serving is before and world.files() == before


@pytest.mark.parametrize("trouble, said", [
    ("failed image", "cr-waf-bake1 did not boot on Nova .No valid host was found"),
    ("slow image", "the boot of every role image on Nova did not happen within"),
])
def test_a_role_image_that_does_not_boot_stops_up_and_leaves_no_server_behind(world, trouble, said):
    world.troubles, world.booting = {trouble}, {"left-by-an-earlier-run": "ACTIVE"}

    with pytest.raises(SystemExit, match=said):
        world.up()

    assert world.booting == {} and world.api.wargames == {}, "a server left booting holds the quota"


def test_an_example_whose_image_this_project_does_not_hold_takes_the_newest_one_baked_from_its_folder(world):
    for name in EXAMPLES:
        del world.images[EXAMPLES[name]["document"]["image"]]
    world.images |= {"old": "w1-20261226-235959", "new": "w1-20261227-000407", "hand": "w1-board-v9",
                     "w2": "w2-20261225-113211"}

    world.up()

    assert [given["document"]["image"] for given in world.api.given] == ["new", "w2"]
    assert world.api.given[0] == {**EXAMPLES["w1"], "document": {**EXAMPLES["w1"]["document"], "image": "new"}}


def test_a_new_vm_whose_cloud_yaml_names_no_baked_role_image_takes_the_newest_of_each(world):
    for ident in ("i-kali", "i-waf", "i-infra"):
        del world.images[ident]
    world.images |= {f"{role}-{day}": f"{role}-202612{day}-010203" for role in ("kali", "waf", "infra") for day in (25, 26)}

    world.up()

    assert ("CR_OPENSTACK_IMAGES=kali=kali-20261226-010203 waf=waf-20261226-010203 infra=infra-20261226-010203"
            in world.read("openstack.env").splitlines())
    assert "waf-20261226-010203 booted" in world.events


@pytest.mark.parametrize("gone, imported, then", [
    (["w2"], ["w1"], "then import wargames/w2/wargame.json on the staff screen and pick that image"),
    (["w1"], [], "then run up again"),
])
def test_an_example_without_an_image_is_left_out_with_the_command_that_makes_one(world, capsys, gone, imported, then):
    for name in gone:
        del world.images[EXAMPLES[name]["document"]["image"]]

    world.up()

    assert list(world.api.wargames) == imported
    [line] = [line for line in capsys.readouterr().out.splitlines() if "is left out" in line]
    assert f"uv run bin/bake wargames/{gone[0]}/image makes one" in line and line.endswith(then)


def test_a_cloud_yaml_that_names_a_retired_key_is_told_which_line_to_delete_and_serves_on(world, capsys):
    document = yaml.safe_load(world.read("deploy/openstack/cloud.yaml"))
    document["network"]["address"], document["keys"] = FLOATING, {"key_name": "mine"}
    world.write("deploy/openstack/cloud.yaml", yaml.safe_dump(document))

    world.up()

    said = capsys.readouterr().out
    assert "cloud.yaml: nothing reads network.address any more; delete that line" in said and "reads keys any more" in said


def test_no_secret_is_printed_or_put_in_a_command_line(world, capsys):
    world.up()
    world.module.main(["down"])

    said = "".join(capsys.readouterr()) + "\n".join(world.commands)
    assert [secret for secret in (PASSWORD, SESSION) if secret in said] == []


@pytest.mark.parametrize("held, imported", [
    ([], ["staff_wargame_import", "staff_wargame_import"]),
    ([{"id": "w1"}, {"id": "w2"}], ["staff_wargame_import w1", "staff_wargame_import w2"]),
    ([{"id": "w1", "version": PASSED, "passed_version": 1}, {"id": "w2"}], []),
    ([{"id": "w1", "deleted": "2026-12-09T00:00:00Z"}], []),
], ids=["new-store", "kept-from-before-versions", "holds-a-version", "staff-deleted-every-wargame"])
def test_the_examples_are_imported_only_into_a_store_that_never_held_a_wargame_version(command, operations, held, imported):
    platform = Stored(operations, held)

    command.import_examples(platform, IMAGES)

    assert platform.changes == imported


@pytest.mark.parametrize("cut", ["import refused", "answer lost"])
def test_an_example_import_cut_short_is_taken_back_so_the_next_up_imports_every_example(command, operations, cut):
    platform = Stored(operations, [], cut)

    with pytest.raises(SystemExit, match="importing w2 answered 0.*deleted again"):
        command.import_examples(platform, IMAGES)

    assert platform.wargames == {} and command.import_examples(platform, IMAGES) == ["w1", "w2"]


def test_up_checks_the_examples_with_no_passed_version_and_leaves_the_staff_s_own_drafts_alone(command, operations):
    platform = Stored(operations, [
        {"id": "w1", "version": FAILED}, {"id": "w2", "version": UNCHECKED},
        {"id": "w3", "version": UNCHECKED, "passed_version": 2}, {"id": "w4", "version": PASSED, "passed_version": 1},
        {"id": "w5", "version": PASSED_BY_THE_IMPORT, "passed_version": 1}, {"id": "w9", "version": FAILED}],
        "check running")
    platform.operation("staff_fabric_build")
    platform.operation("staff_leftovers_remove")

    assert set(command.check_examples(platform, [])) == {"w1", "w2", "w5"}


@pytest.mark.parametrize("troubles, said", [
    (["fabric drifted"], "range_drifted"),
    (["another number"], "wargames/w1/wargame.json was stored as w2"),
    (["answer lost", "delete refused"], "could not be deleted again"),
    (["check failed"], "the check of w1, w2 did not pass"),
    (["slot failed"], "slot 2: the stack failed"),
])
def test_an_up_that_cannot_go_on_stops_with_the_reason(world, operations, troubles, said):
    world.api = Stored(operations, [], *troubles)

    with pytest.raises(SystemExit, match=said):
        world.up()


def test_with_no_range_kept_ready_up_waits_for_no_build(world):
    world.api.kept_ready = 0

    world.up()

    assert world.api.pool == "building"


def test_down_backs_the_store_up_then_deletes_the_ranges_and_then_stops_the_containers(world, capsys):
    world.up()
    world.events.clear()
    world.module.main(["down"])

    assert world.events == ["backed up", "containers removed", "disabled at boot"]
    assert (world.api.pool, world.api.fabric) == ("none", "none")
    world.module.main(["down"])
    assert "nothing to take down" in capsys.readouterr().out and world.events[-1] == "disabled at boot"


@pytest.mark.parametrize("trouble, said", [
    ("held", "(?s)so nothing was changed.*slot 1, w1, allocation 7$"),
    ("failed backup", "no snapshot"),
    ("pool refused", "range_unavailable"),
])
def test_a_down_that_cannot_keep_the_store_or_would_cut_a_learner_off_stops_no_container(world, trouble, said):
    world.up()
    world.troubles, world.api.troubles, world.api.held = {trouble}, {trouble}, 7 if trouble == "held" else None

    with pytest.raises(SystemExit, match=said):
        world.module.main(["down"])
    assert world.serving is not None and world.api.fabric == "built"

    if trouble == "held":
        world.module.main(["down", "--interrupt"])
        assert world.serving is None
