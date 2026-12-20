import ast
import importlib.util
import inspect
import io
import itertools
import re
import signal
import subprocess
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "bin/cloud"


@pytest.fixture(autouse=True)
def signal_handlers_kept():
    kept = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGHUP)}
    yield
    for number, handler in kept.items():
        signal.signal(number, handler)


def command():
    loader = SourceFileLoader("cr_cloud_command", str(COMMAND))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("cr_cloud_command", loader))
    loader.exec_module(module)
    return module


def slots(*states):
    return {"slots": [{"slot": number, "refill": {"state": state, "reason": "the stack failed" if state == "failed"
                                                  else ""}} for number, state in enumerate(states, start=1)]}


class Platform:
    def __init__(self, fabric=None, refills=None, removed=(), standing=(), kept_ready=1):
        self.calls = []
        self.kept_ready = kept_ready
        self.standing = iter(standing)
        self.removed = list(removed)
        self.fabric = fabric or (200, {"present": [], "clean": True})
        self.refills = iter(refills or [slots("running", "running"), slots("idle", "running"), slots("idle", "idle")])

    def __call__(self, verb, path):
        self.calls.append((verb, path))
        if (verb, path) == ("POST", "/fabric/"):
            return self.fabric
        if (verb, path) == ("POST", "/pool/"):
            return 200, slots("running", "running")
        if (verb, path) == ("GET", "/"):
            return 200, next(self.refills)
        if (verb, path) == ("GET", "/places/"):
            return 200, {"kept_ready": self.kept_ready}
        if (verb, path) == ("GET", "/pool/"):
            return 200, {"slots": [{"slot": 1, "servers": servers} for servers in [next(self.standing, [])]]}
        return 200, {"removed": self.removed}


def converge(platform, clock=None):
    module = command()
    module.prepare(platform)
    ticks = itertools.count()
    return module.fill(platform, sleep=lambda seconds: None, clock=clock or (lambda: next(ticks)))


def test_up_builds_the_fabric_then_fills_the_pool_and_waits_until_every_slot_is_built_and_set_up():
    platform = Platform()

    assert [slot["refill"]["state"] for slot in converge(platform)] == ["idle", "idle"]

    assert [call for call in platform.calls if call[0] == "POST"] == [("POST", "/fabric/"), ("POST", "/pool/")]
    assert platform.calls.count(("GET", "/")) == 3, "a second slot still building is waited for, not skipped"


def test_what_an_earlier_range_left_is_removed_before_the_pool_is_filled(capsys):
    platform = Platform(removed=[{"kind": "server", "id": "srv-cr-range"}])

    converge(platform)

    assert platform.calls[:3] == [("POST", "/fabric/"), ("DELETE", "/leftovers/"), ("POST", "/pool/")], (
        "the old range host holds 6 vCPU and 16 GB of the quota the pool's slot VMs need")
    assert "server srv-cr-range" in capsys.readouterr().out


def test_a_drifted_fabric_stops_up_before_any_slot_boots():
    platform = Platform(fabric=(503, {"errors": [{"path": "", "code": "range_drifted"}]}))

    with pytest.raises(SystemExit, match="range_drifted"):
        converge(platform)
    assert platform.calls == [("POST", "/fabric/")]


def test_with_no_range_kept_ready_up_fills_nothing_and_waits_for_no_build(capsys):
    platform = Platform(refills=[slots("running", "idle")], kept_ready=0)

    filled = converge(platform, clock=itertools.count().__next__)

    assert ("POST", "/pool/") in platform.calls and ("GET", "/") not in platform.calls, (
        "a learner's range still building is not waited for when no wargame keeps a range ready")
    assert [slot["slot"] for slot in filled] == [1, 2]
    assert "a range is built when a learner presses" in capsys.readouterr().out


def test_init_checks_the_quota_for_max_ranges_or_reads_the_ranges_it_holds(capsys):
    module = command()
    small = {"name": "dba.small", "ram": 2048, "vcpus": 1, "disk": 20, "id": "s", "public": True}
    platform = {"name": "m1.large", "ram": 8192, "vcpus": 4, "disk": 80, "id": "p", "public": True}
    chosen = {"platform": platform, **{role: small for role in module.settings.ROLES}}
    held = type("Quota", (), {"instances": 24, "cores": 40, "ram": 65536, "floating_ips": 2})()

    class Admin:
        compute = type("Compute", (), {"get_quota_set": staticmethod(lambda project: held)})()
        network = type("Network", (), {"get_quota": staticmethod(lambda project: held)})()

    project = type("Project", (), {"id": "p", "name": "fsl-range"})()

    assert module.quota(Admin(), project, chosen, 0) == 5, "23 instances left over the platform hold five ranges"
    assert "5 ranges at once (read from the quota" in capsys.readouterr().out
    assert module.quota(Admin(), project, chosen, 3) == 3
    with pytest.raises(module.Refused, match="cannot hold the platform and 6 ranges"):
        module.quota(Admin(), project, chosen, 6)


def test_a_slot_that_failed_to_build_stops_up_with_its_reason():
    with pytest.raises(SystemExit, match="slot 2: the stack failed"):
        converge(Platform(refills=[slots("idle", "failed")]))


def test_up_and_down_call_only_range_operations_the_schema_has():
    from bots import tools

    module = command()
    entries = tools.operation_entries(tools.contract())

    assert {path for _, path in module.RANGE_CALLS} == {"/", "/fabric/", "/leftovers/", "/pool/", "/places/"}
    assert all(entries[name][:2] == (verb.lower(), f"/api/staff/range{path}")
               for (verb, path), name in module.RANGE_CALLS.items())


class Cli:
    def __init__(self, servers=b"[]", status=b"CREATE_COMPLETE", address=b"203.0.113.7",
                 network=b"net-stack", stacks=b""):
        self.ran = []
        self.answers = {"list": servers, "show": status, "output": address, "resource": network}
        self.stacks = stacks

    def __call__(self, argv, stdin=None, check=True):
        self.ran.append(argv)
        if argv[1:3] == ["stack", "list"]:
            return subprocess.CompletedProcess(argv, 0, stdout=self.stacks)
        if argv[1:3] == ["network", "show"]:
            return subprocess.CompletedProcess(argv, 0, stdout=b"cr-platform\n")
        said = self.answers.get(argv[2], b"")
        return subprocess.CompletedProcess(argv, 0 if said is not None else 1, stdout=said or b"")


LEFT_BUILDER = (b'[{"ID": "srv-1", "Name": "cr-build-cr-edge", "Properties": {"cr_image": "cr-edge"},'
                b' "Networks": {"cr-platform": ["10.20.0.9"]}},'
                b' {"ID": "srv-2", "Name": "cr-build-mine", "Properties": {},'
                b' "Networks": {"cr-platform": ["10.20.0.8"]}},'
                b' {"ID": "srv-3", "Name": "cr-build-cr-edge", "Properties": {"cr_image": "cr-edge"},'
                b' "Networks": {"other-platform": ["10.40.0.9"]}}]')


def take_down(platform, cli):
    clock = itertools.count()
    command().take_down(platform, "cr-platform", cli, sleep=lambda seconds: None, clock=lambda: next(clock))


def test_down_deletes_the_slot_stacks_waits_for_them_then_removes_the_fabric_then_the_stack():
    platform, cli = Platform(standing=[[{"host": "cr-slot-1", "status": "DELETING"}]]), Cli()

    take_down(platform, cli)

    assert platform.calls == [("DELETE", "/pool/"), ("GET", "/pool/"), ("GET", "/pool/"), ("DELETE", "/fabric/")], (
        "a slot VM's control port stands on cr-mgmt until Heat has deleted its stack")
    assert cli.ran[-1] == ["openstack", "stack", "delete", "--yes", "--wait", "cr-platform"]


def test_down_removes_builders_first_because_their_ports_hold_the_platform_network():
    cli = Cli(servers=LEFT_BUILDER)

    take_down(Platform(), cli)

    assert cli.ran[-2:] == [["openstack", "server", "delete", "--wait", "srv-1"],
                            ["openstack", "stack", "delete", "--yes", "--wait", "cr-platform"]], (
        "srv-2 is named like a builder but carries no cr_image property, so it is not ours")


def test_only_builders_on_this_stack_s_network_are_removed():
    cli = Cli(servers=LEFT_BUILDER)

    assert command().rebuild.remove_builders("cr-platform", cli) == ["srv-1"]

    assert ["openstack", "network", "show", "net-stack", "-f", "value", "-c", "name"] in cli.ran
    assert ["openstack", "stack", "resource", "show", "cr-platform", "network",
            "-f", "value", "-c", "physical_resource_id"] in cli.ran


def test_a_stack_without_its_network_has_no_builders_to_remove():
    cli = Cli(servers=LEFT_BUILDER, network=None)

    assert command().rebuild.remove_builders("cr-platform", cli) == []
    assert not [argv for argv in cli.ran if argv[1:3] in (["server", "list"], ["server", "delete"])]


class HeldNetwork(Cli):
    PORTS = (b'[{"ID": "port-router", "Device Owner": "network:router_interface"},'
             b' {"ID": "port-platform", "Device Owner": "compute:nova"},'
             b' {"ID": "port-dev", "Device Owner": "compute:nova"}]')
    DEVICES = {"port-platform": b"srv-platform\n", "port-dev": b"srv-dev\n"}

    def __call__(self, argv, stdin=None, check=True):
        if argv[1:3] == ["port", "list"]:
            self.ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=self.PORTS)
        if argv[1:3] == ["port", "show"]:
            self.ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=self.DEVICES[argv[3]])
        if argv[1:3] == ["server", "show"]:
            self.ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=b"cr-dev\n")
        if argv[1:4] == ["stack", "resource", "show"] and argv[5] == "server":
            self.ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=b"srv-platform\n")
        return super().__call__(argv, stdin, check)


def test_a_server_of_someone_else_on_the_stack_s_network_stops_the_delete_before_anything_is_deleted():
    cli = HeldNetwork()

    with pytest.raises(SystemExit, match="cr-dev has a port on stack cr-platform's network"):
        command().rebuild.delete_stack("cr-platform", cli)

    assert not [argv for argv in cli.ran if "delete" in argv], (
        "a floating IP on that server keeps the router interface, so Heat would fail halfway")


def test_only_the_stack_s_own_server_on_its_network_lets_the_delete_go_on():
    class OwnOnly(HeldNetwork):
        PORTS = b'[{"ID": "port-platform", "Device Owner": "compute:nova"}]'

    cli = OwnOnly()

    command().rebuild.delete_stack("cr-platform", cli)

    assert cli.ran[-1] == ["openstack", "stack", "delete", "--yes", "--wait", "cr-platform"]


def test_a_failed_stack_has_no_working_platform_so_up_rebuilds_it():
    cli = Cli(status=b"CREATE_FAILED")

    assert command().rebuild.working_address("cr-platform", cli) is None
    assert not [argv for argv in cli.ran if argv[2] == "output"]


def test_a_failed_stack_is_taken_down_without_asking_its_platform_and_its_slot_stacks_with_it(capsys):
    cli = Cli(servers=LEFT_BUILDER, status=b"DELETE_FAILED", stacks=b"stack-1\nstack-4\n")

    command().take_down_broken("cr-platform", "is DELETE_FAILED and has no platform to ask", cli)

    servers_listed = cli.ran.index(["openstack", "stack", "list", "--tags", "cr-range", "-f", "value", "-c", "ID"])
    lans_listed = cli.ran.index(["openstack", "stack", "list", "--tags", "cr-lans", "-f", "value", "-c", "ID"])
    assert servers_listed < lans_listed, "a slot's networks go once its servers are gone"
    assert cli.ran[servers_listed + 1] == ["openstack", "stack", "delete", "--yes", "--wait", "stack-1", "stack-4"]
    assert ["openstack", "server", "delete", "--wait", "srv-1"] in cli.ran
    assert cli.ran[-1][:3] == ["openstack", "stack", "delete"]
    assert "DELETE_FAILED" in capsys.readouterr().out


def test_a_working_stack_whose_address_cannot_be_read_is_not_taken_for_a_missing_one():
    cli = Cli(address=None)

    with pytest.raises(SystemExit, match="CREATE_COMPLETE but its address output cannot be read"):
        command().rebuild.working_address("cr-platform", cli)


def test_a_stack_heat_is_still_working_on_is_left_alone():
    with pytest.raises(SystemExit, match="DELETE_IN_PROGRESS"):
        command().rebuild.working_address("cr-platform", Cli(status=b"DELETE_IN_PROGRESS"))


def test_down_stops_before_the_stack_if_the_range_will_not_come_down():
    class Refusing(Platform):
        def __call__(self, verb, path):
            self.calls.append((verb, path))
            return 503, {"errors": [{"path": "", "code": "range_unavailable"}]}

    ran = []
    with pytest.raises(SystemExit, match="range_unavailable"):
        command().take_down(Refusing(), "cr-platform", ran.append)
    assert not ran


class StandingStack:
    def __init__(self, monkeypatch, holds, status="CREATE_COMPLETE"):
        self.module = command()
        self.calls = []
        rebuild = self.module.rebuild
        self.cli = Cli(servers=LEFT_BUILDER, status=status.encode())
        monkeypatch.setattr(rebuild, "load", lambda args: (
            type("Cloud", (), {"stack": "cr-platform", "key_file": "~/key", "range_key": "~/range",
                               "backups_keep": 1})(), {}))
        monkeypatch.setattr(rebuild, "run", self.cli)
        monkeypatch.setattr(rebuild, "stack_status",
                            lambda stack, run=None: status if stack == "cr-platform" else None)
        monkeypatch.setattr(rebuild, "address_of", lambda stack, run=None: "203.0.113.7")
        monkeypatch.setattr(rebuild, "holds_store", lambda old: holds)
        monkeypatch.setattr(rebuild, "start_platform", lambda old: self.calls.append("start"))
        monkeypatch.setattr(rebuild, "keep_range_key", lambda key, old: self.calls.append("key"))
        monkeypatch.setattr(rebuild, "back_up", lambda old, keep, kind=None: self.calls.append("back_up"))
        monkeypatch.setattr(rebuild, "wait_for_api", lambda address: self.calls.append("api"))
        monkeypatch.setattr(self.module, "take_down", lambda call, stack, run: self.calls.append("take_down"))

    def down(self):
        self.module.down(self.module.arguments(["down"]))
        return self.calls


def test_down_on_a_platform_that_never_stored_anything_deletes_the_stack_without_a_backup(monkeypatch, capsys):
    stack = StandingStack(monkeypatch, holds=False)

    assert stack.down() == []

    assert ["openstack", "server", "delete", "--wait", "srv-1"] in stack.cli.ran
    assert stack.cli.ran[-1][:3] == ["openstack", "stack", "delete"]
    assert "nothing to back up" in capsys.readouterr().out


def test_down_on_a_platform_that_holds_a_store_backs_it_up_before_anything_is_deleted(monkeypatch):
    stack = StandingStack(monkeypatch, holds=True)

    assert stack.down() == ["start", "key", "back_up", "api", "take_down"], (
        "a store beside a stopped container is backed up through docker exec, so the container is "
        "started first, as up and up --replace do, and its API is waited for before the range is "
        "taken down through it")
    assert not [argv for argv in stack.cli.ran if argv[1:3] == ["stack", "delete"]]


def test_down_on_a_platform_whose_container_will_not_start_deletes_nothing(monkeypatch):
    stack = StandingStack(monkeypatch, holds=True)

    def stuck(old):
        raise SystemExit("the cr-platform container on ubuntu@203.0.113.7 is not running and did not start")

    monkeypatch.setattr(stack.module.rebuild, "start_platform", stuck)
    with pytest.raises(SystemExit, match="did not start"):
        stack.down()
    assert stack.calls == []
    assert not [argv for argv in stack.cli.ran if argv[1:3] in (["stack", "delete"], ["server", "delete"])]


def test_down_on_a_platform_that_cannot_be_asked_deletes_nothing(monkeypatch):
    stack = StandingStack(monkeypatch, holds=False)

    def unreachable(old):
        raise SystemExit("cannot tell whether ubuntu@203.0.113.7 holds the platform's store")

    monkeypatch.setattr(stack.module.rebuild, "holds_store", unreachable)
    with pytest.raises(SystemExit, match="cannot tell"):
        stack.down()
    assert not [argv for argv in stack.cli.ran if argv[1:3] in (["stack", "delete"], ["server", "delete"])]


def test_down_on_a_working_stack_whose_address_cannot_be_read_deletes_nothing(monkeypatch):
    stack = StandingStack(monkeypatch, holds=True)
    monkeypatch.setattr(stack.module.rebuild, "address_of", lambda stack, run=None: None)

    with pytest.raises(SystemExit, match="cannot be read, so nothing was deleted"):
        stack.down()
    assert stack.calls == []
    assert not [argv for argv in stack.cli.ran if argv[1:3] in (["stack", "delete"], ["server", "delete"])]


def test_up_on_a_standing_stack_finishes_its_hand_over_and_replace_makes_a_new_vm(monkeypatch):
    module = command()
    rebuild = module.rebuild
    calls = []
    monkeypatch.setattr(rebuild, "load", lambda args: (object(), {}))
    monkeypatch.setattr(rebuild, "working_address", lambda stack: "203.0.113.7")
    monkeypatch.setattr(rebuild, "standing_name", lambda stack, run=None: stack)
    monkeypatch.setattr(rebuild, "resume", lambda cloud, environment, address, sideload: calls.append("resume"))
    monkeypatch.setattr(rebuild, "rebuild", lambda cloud, environment, sideload: calls.append("rebuild")
                        or "203.0.113.8")
    monkeypatch.setattr(module, "prepare", lambda call: calls.append("prepare"))
    monkeypatch.setattr(module, "fill", lambda call: calls.append("fill"))
    monkeypatch.setattr(module, "import_examples", lambda call: calls.append("import") or ["w1"])
    monkeypatch.setattr(module, "check_examples", lambda call, imported: calls.append(("check", imported)))
    monkeypatch.setattr(module.os, "environ", {})
    cloud = type("Cloud", (), {"stack": "cr-platform"})()
    monkeypatch.setattr(rebuild, "load", lambda args: (cloud, {}))

    module.up(module.arguments(["up"]))
    module.up(module.arguments(["up", "--replace"]))

    assert calls == ["resume", "import", "prepare", ("check", ["w1"]), "fill", "rebuild", "import", "prepare",
                     ("check", ["w1"]), "fill"], (
        "the pool builds only a passed version, so a new store's examples are checked before the pool is filled")


def test_every_line_up_prints_starts_with_the_time_it_was_printed():
    written = io.StringIO()
    stamped = command().Stamped(written, now=lambda: (2026, 11, 17, 9, 5, 7, 0, 321, 0))

    print("slot standing", file=stamped)
    stamped.write("configure: 503\ntrying ")
    stamped.write("again\n")

    assert written.getvalue() == "09:05:07 slot standing\n09:05:07 configure: 503\n09:05:07 trying again\n"


def test_a_printed_line_starts_with_the_time_in_utc9_whatever_the_host_zone(monkeypatch):
    module = command()
    monkeypatch.setattr(module.time, "time", lambda: 1795811625.0)
    written = io.StringIO()

    print("slot standing", file=module.Stamped(written))

    assert written.getvalue() == "05:33:45 slot standing\n"


def test_a_replace_counts_the_replaces_of_its_own_day(tmp_path):
    module = command()
    counter = tmp_path / "work/replaces.txt"

    counts = [module.replaces_today(day, counter) for day in ("2026-11-27", "2026-11-28", "2026-11-28")]

    assert counts == [1, 1, 2]


def test_up_replace_says_what_dev_holds_that_the_vm_does_not_before_it_starts(monkeypatch, tmp_path, capsys):
    module = command()
    calls = []
    monkeypatch.setattr(module, "REPLACE_COUNTER", tmp_path / "replaces.txt")
    monkeypatch.setattr(module, "undeployed_commits", lambda: calls.append("facts") or "on dev, not deployed: 2")
    monkeypatch.setattr(module, "up", lambda args: calls.append("up") or "203.0.113.8")

    module.main(["up", "--replace"])
    module.main(["up"])

    out = capsys.readouterr().out
    assert calls == ["facts", "up", "up"]
    assert "on dev, not deployed: 2" in out and "replace 1 today" in out
    assert (tmp_path / "replaces.txt").read_text().count("\n") == 1


def test_the_undeployed_commits_come_from_bin_facts(monkeypatch):
    module = command()
    asked = []
    monkeypatch.setattr(module.subprocess, "run", lambda argv, **kw: asked.append(argv) or subprocess.CompletedProcess(
        argv, 0, stdout="on dev, not deployed: 0\n"))

    assert module.undeployed_commits() == "on dev, not deployed: 0"
    assert asked[-1][-2:] == [str(module.FACTS), "--undeployed"]


def test_up_refresh_refreshes_the_standing_vm_in_place_and_builds_nothing(monkeypatch, capsys):
    module = command()
    rebuild = module.rebuild
    calls = []
    cloud = type("Cloud", (), {"stack": "cr-platform", "ref": "dev"})()
    monkeypatch.setattr(rebuild, "load", lambda args: (cloud, {}))
    monkeypatch.setattr(rebuild, "sign_in", lambda environment: None)
    monkeypatch.setattr(rebuild, "standing_name", lambda stack, run=None: stack)
    monkeypatch.setattr(rebuild, "working_address", lambda stack: "203.0.113.7")
    monkeypatch.setattr(rebuild, "refresh", lambda cloud, address: calls.append(("refresh", address)) or 41.6)
    for name in ("rebuild", "resume"):
        monkeypatch.setattr(rebuild, name, lambda *args, name=name: calls.append(name))
    monkeypatch.setattr(module, "prepare", lambda call: calls.append("prepare"))
    monkeypatch.setattr(module, "fill", lambda call: calls.append("fill"))
    monkeypatch.setattr(module, "import_examples", lambda call: calls.append("import") or [])
    monkeypatch.setattr(module, "check_examples", lambda call, imported: calls.append(("check", imported)))
    monkeypatch.setattr(module, "before_a_replace", lambda: calls.append("replace counted"))

    module.main(["up", "--refresh"])

    assert calls == [("refresh", "203.0.113.7"), "import", ("check", [])]
    assert "to dev in 42s" in capsys.readouterr().out


def test_up_refresh_refuses_with_no_standing_vm_and_goes_with_neither_replace_nor_sideload(monkeypatch):
    module = command()
    rebuild = module.rebuild
    cloud = type("Cloud", (), {"stack": "cr-platform", "ref": "dev"})()
    monkeypatch.setattr(rebuild, "load", lambda args: (cloud, {}))
    monkeypatch.setattr(rebuild, "sign_in", lambda environment: None)
    monkeypatch.setattr(rebuild, "standing_name", lambda stack, run=None: stack)
    monkeypatch.setattr(rebuild, "working_address", lambda stack: None)

    with pytest.raises(SystemExit, match="no platform VM stands"):
        module.main(["up", "--refresh"])
    for wrong in (["up", "--refresh", "--replace"], ["up", "--refresh", "--sideload", "bots=x.tar"],
                  ["down", "--refresh"]):
        with pytest.raises(SystemExit):
            module.arguments(wrong)


class Store:
    def __init__(self, listed):
        self.listed = listed
        self.calls = []

    def operation(self, operation_id, body=None, **named):
        self.calls.append((operation_id, named))
        if operation_id == "staff_wargames":
            return 200, self.listed
        made = named.get("into") or f"w{len([one for one in self.calls if one[0] == 'staff_wargame_import'])}"
        return 201, {"id": made}


def test_up_imports_the_example_wargames_into_a_store_that_holds_none():
    store = Store([])

    assert command().import_examples(store) == ["w1", "w2"]
    assert store.calls == [("staff_wargames", {"include_deleted": True}), ("staff_wargame_import", {"into": None}),
                           ("staff_wargame_import", {"into": None})]


def test_up_gives_the_wargames_a_store_kept_from_before_their_versions_their_example_documents():
    store = Store([{"id": "w1", "version": None}, {"id": "w2", "version": None}])

    assert command().import_examples(store) == ["w1", "w2"]
    assert [named for name, named in store.calls if name == "staff_wargame_import"] == [{"into": "w1"}, {"into": "w2"}]


def test_up_imports_nothing_into_a_store_that_already_holds_a_wargame_version():
    store = Store([{"id": "w1", "version": {"number": 3}}, {"id": "w2", "version": None}])

    assert command().import_examples(store) == []
    assert store.calls == [("staff_wargames", {"include_deleted": True})]


def test_up_imports_nothing_into_a_store_whose_staff_deleted_every_wargame():
    store = Store([{"id": "w1", "version": {"number": 1}, "deleted": "2026-12-09T00:00:00Z"},
                   {"id": "w2", "version": {"number": 1}, "deleted": "2026-12-09T00:00:00Z"}])

    assert command().import_examples(store) == []
    assert store.calls == [("staff_wargames", {"include_deleted": True})]


def test_an_example_stored_under_another_number_stops_up():
    class Numbered(Store):
        def operation(self, operation_id, body=None, **named):
            status, body = super().operation(operation_id, body, **named)
            return (status, {"id": "w3"}) if named.get("into") is None and operation_id != "staff_wargames" else (
                status, body)

    with pytest.raises(SystemExit, match="wargames/w2/wargame.json was stored as w3"):
        command().import_examples(Numbered([{"id": "w1", "version": None}]))


class CutShort:
    def __init__(self, failing=None, stored_anyway=False, deletes=True):
        self.stored, self.calls = {}, []
        self.failing, self.stored_anyway, self.deletes = failing, stored_anyway, deletes

    def operation(self, operation_id, body=None, **named):
        self.calls.append((operation_id, named))
        if operation_id == "staff_wargames":
            return 200, [{"id": wargame, "version": {"number": 1, "check_result": {"passed_by": "import"}}}
                         for wargame in self.stored]
        if operation_id == "staff_wargame_delete":
            if not self.deletes:
                return 0, {"errors": [{"code": "unreachable", "detail": "connection refused"}]}
            return (204, {}) if self.stored.pop(named["wargame_id"], None) else (404, {"errors": [{"code": "not_found"}]})
        made = named.get("into") or f"w{len(self.stored) + 1}"
        if len([one for one in self.calls if one[0] == "staff_wargame_import"]) == self.failing:
            if self.stored_anyway:
                self.stored[made] = document_of(body)
            return 0, {"errors": [{"code": "unreachable", "detail": "connection reset"}]}
        self.stored[made] = document_of(body)
        return 201, {"id": made}


def document_of(body):
    return body["wargame"]["name"]


@pytest.mark.parametrize("stored_anyway", [False, True], ids=["refused", "stored-but-the-answer-was-lost"])
def test_an_example_import_cut_short_is_taken_back_so_the_next_up_imports_every_example(stored_anyway):
    store = CutShort(failing=2, stored_anyway=stored_anyway)

    with pytest.raises(SystemExit, match="importing w2 answered 0") as refused:
        command().import_examples(store)

    assert store.stored == {}, (
        f"the up that imported w1 and was cut off before w2 left {sorted(store.stored)}; every later up sees a "
        f"store that held a wargame and never imports the rest")
    assert "deleted again" in str(refused.value)
    store.failing = None
    assert command().import_examples(store) == ["w1", "w2"]


def test_an_example_import_cut_short_names_what_it_could_not_take_back():
    store = CutShort(failing=2, deletes=False)

    with pytest.raises(SystemExit, match=r"w1 \(0: unreachable connection refused\) could not be deleted"):
        command().import_examples(store)


def test_up_calls_only_wargame_operations_the_schema_has():
    from bots import tools

    entries = tools.operation_entries(tools.contract())

    assert {"staff_wargames", "staff_wargame_import", "staff_wargame_delete", "staff_wargame_check",
            "staff_wargame_check_progress"} <= set(entries)
    assert ("wargame_id", "path") in {(one["name"], one["in"]) for one in entries["staff_wargame_delete"][2]["parameters"]}
    assert ("include_deleted", "query") in {(one["name"], one["in"]) for one in entries["staff_wargames"][2]["parameters"]}
    assert ("into", "query") in {(one["name"], one["in"]) for one in entries["staff_wargame_import"][2]["parameters"]}


PASSED_LINE = {"code": "range_ready", "subject": "", "passed": True, "detail": ""}
FAILED_LINE = {"code": "judge_file", "subject": "reset", "passed": False, "detail": "app 755"}


class Checking:
    def __init__(self, listed, ended=None, started=202):
        self.listed, self.calls, self.started = listed, [], started
        self.ended = ended or {}
        self.reads = itertools.count()

    def operation(self, operation_id, body=None, **named):
        self.calls.append((operation_id, named.get("wargame_id")))
        if operation_id == "staff_wargames":
            return 200, self.listed
        if operation_id == "staff_wargame_check":
            if self.started == 409:
                return 409, {"errors": [{"path": "", "code": "check_running"}]}
            return self.started, {"wargame": named["wargame_id"], "version": 1, "allocation": 7}
        state = "running" if next(self.reads) == 0 else self.ended.get(named["wargame_id"], "passed")
        lines = [PASSED_LINE] if state != "failed" else [PASSED_LINE, FAILED_LINE]
        return 200, {"wargame": named["wargame_id"], "version": 1, "state": state, "lines": lines}


def checked(platform, imported):
    clock = itertools.count()
    return command().check_examples(platform, imported, sleep=lambda seconds: None, clock=lambda: next(clock))


def test_up_checks_the_examples_it_imported_waits_for_each_and_prints_its_lines(capsys):
    platform = Checking([{"id": "w1", "version": {"check_result": None}}, {"id": "w2", "version": None}])

    assert checked(platform, ["w1", "w2"]) == {"w1": "passed", "w2": "passed"}

    assert [one for one in platform.calls if one[0] == "staff_wargame_check"] == [
        ("staff_wargame_check", "w1"), ("staff_wargame_check", "w2")]
    out = capsys.readouterr().out
    assert "w1 version 1: passed" in out and "ok   range_ready: " in out


def test_up_checks_a_version_the_old_import_passed_without_a_check():
    platform = Checking([{"id": "w1", "version": {"check_result": {"passed_by": "import"}}, "passed_version": 1},
                         {"id": "w2", "version": {"check_result": {"state": "passed", "lines": []}},
                          "passed_version": 1}])

    assert checked(platform, []) == {"w1": "passed"}


def test_up_checks_nothing_when_every_version_holds_a_check_of_its_own():
    platform = Checking([{"id": "w1", "version": {"check_result": {"state": "passed", "lines": []}},
                          "passed_version": 1}])

    assert checked(platform, []) == {}
    assert platform.calls == [("staff_wargames", None)]


def test_a_check_already_running_is_followed_not_refused():
    platform = Checking([{"id": "w1", "version": {"check_result": {"passed_by": "import"}}}], started=409)

    assert checked(platform, []) == {"w1": "passed"}


def test_an_example_whose_check_fails_stops_up_after_printing_the_failed_line(capsys):
    platform = Checking([{"id": "w1", "version": None}], ended={"w1": "failed"})

    with pytest.raises(SystemExit, match="the check of w1 did not pass"):
        checked(platform, ["w1"])
    assert "FAIL judge_file reset: app 755" in capsys.readouterr().out


def test_up_checks_again_an_example_an_earlier_run_left_with_no_passed_version():
    platform = Checking([
        {"id": "w1", "version": {"check_state": "failed", "check_result": {"state": "failed", "lines": []}},
         "passed_version": None},
        {"id": "w2", "version": {"check_state": "unchecked", "check_result": None}, "passed_version": None},
        {"id": "w9", "version": {"check_state": "failed", "check_result": {"state": "failed", "lines": []}},
         "passed_version": None},
        {"id": "w3", "version": {"check_state": "unchecked", "check_result": None}, "passed_version": 2}])

    assert checked(platform, []) == {"w1": "passed", "w2": "passed"}, (
        "an interrupted or failed check of an example left it out of the lobby, and no screen starts a check; "
        "a staff wargame of its own and a draft over a passed version are the staff's to check")


README = ROOT / "README.md"
UP_STEP_WORDS = {"import_examples": "예제 워게임", "prepare": "남긴 자원", "check_examples": "점검",
                 "fill": "미리 켜 둘 range"}


def readme_section(heading: str) -> str:
    text = README.read_text(encoding="utf-8")
    start = text.index(f"\n### {heading}\n") + 1
    return text[start:text.index("\n### ", start)]


def test_the_readme_lists_the_up_steps_in_the_order_up_takes_them():
    calls = [node for node in ast.walk(ast.parse(inspect.getsource(command().up)))
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
    called = [node.func.id for node in sorted(calls, key=lambda node: (node.lineno, node.col_offset))]
    steps = [" ".join(step.split()) for step in re.findall(r"^\d+\. (.+(?:\n(?!\d+\. )\S.*)*)", readme_section("up"), re.M)]
    taken = [next((number for number, step in enumerate(steps) if word in step), None) for word in UP_STEP_WORDS.values()]

    assert [name for name in called if name[0].islower()] == list(UP_STEP_WORDS)
    assert None not in taken and taken == sorted(taken), (taken, steps)
    assert "0(기본)이면" in steps[taken[-1]], steps[taken[-1]]


def test_the_readme_says_init_takes_the_shell_s_os_variables_before_the_kolla_admin_entry():
    module = command()
    source = inspect.getsource(module.admin_connection)
    variable = re.search(r'environ\.get\("(OS_\w+)"\)', source)[1]
    said = " ".join(readme_section("init").split())

    assert source.index(variable) < source.index("KOLLA_CLOUDS.is_file()")
    assert f"`{variable}`" in said and said.index(f"`{variable}`") < said.index(f"`{module.KOLLA_ADMIN}`"), said
