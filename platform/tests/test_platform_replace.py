import importlib.util
import subprocess
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def rebuild_module():
    loader = SourceFileLoader("cr_platform_rebuild", str(ROOT / "bin/platform-rebuild"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("cr_platform_rebuild", loader))
    loader.exec_module(module)
    return module


class Cloud:
    def __init__(self, standing=("cr-platform",), created=0):
        self.ran = []
        self.standing = set(standing)
        self.created = created

    def sleep(self, seconds):
        pass

    def clock(self):
        return 0.0

    def __call__(self, argv, stdin=None, check=True):
        self.ran.append(argv)
        said, code = b"", 0
        if argv[1:3] == ["stack", "show"]:
            said, code = (b"CREATE_COMPLETE\n", 0) if argv[3] in self.standing else (b"", 1)
        elif argv[1:4] == ["stack", "resource", "show"]:
            said = f"{argv[5]}-of-{argv[4]}\n".encode()
        elif argv[1:3] == ["port", "list"]:
            said = b"mgmt-port\n" if "--server" in argv else b"[]"
        elif argv[1:3] == ["server", "list"]:
            said = b"[]"
        elif argv[1:3] == ["stack", "create"]:
            code = self.created
        if check and code:
            raise SystemExit(f"{argv[0]} exited {code}")
        return subprocess.CompletedProcess(argv, code, stdout=said, stderr=b"no valid host")


def commands(cloud, *heads):
    return [argv[1:] for argv in cloud.ran if tuple(argv[1:3]) in heads or tuple(argv[1:4]) in heads]


def test_the_new_platform_stack_is_made_under_the_name_the_standing_one_does_not_hold():
    rebuild = rebuild_module()

    assert rebuild.standing_name("cr-platform", Cloud(standing=("cr-platform",))) == "cr-platform"
    assert rebuild.standing_name("cr-platform", Cloud(standing=("cr-platform-b",))) == "cr-platform-b"
    assert rebuild.standing_name("cr-platform", Cloud(standing=())) == "cr-platform"
    assert rebuild.beside("cr-platform", "cr-platform") == "cr-platform-b"
    assert rebuild.beside("cr-platform", "cr-platform-b") == "cr-platform"
    with pytest.raises(SystemExit, match="both cr-platform and cr-platform-b stand"):
        rebuild.standing_name("cr-platform", Cloud(standing=("cr-platform", "cr-platform-b")))


def test_with_both_stacks_standing_the_new_one_is_kept_only_when_its_vm_took_its_hand_over():
    rebuild = rebuild_module()

    with pytest.raises(SystemExit) as refused:
        rebuild.standing_name("cr-platform", Cloud(standing=("cr-platform", "cr-platform-b")))

    said = str(refused.value)
    assert "sudo test -s /opt/cr/openstack-password" in said and "point the floating IP back" in said, (
        "a replace stopped after the floating IP moved leaves it on the new VM, whose store is empty until its "
        f"hand-over; the old VM holds the only live store, so the advice may not be to delete it: {said}")


def test_a_new_stack_that_fails_is_deleted_and_the_standing_one_is_never_touched():
    rebuild = rebuild_module()
    cloud = Cloud(created=1)

    with pytest.raises(SystemExit, match="the platform that served is left as it was"):
        rebuild.create_beside(["--parameter", "image=x"], "cr-platform-b", cloud)

    assert commands(cloud, ("stack", "create"), ("stack", "delete")) == [
        ["stack", "create", "--wait", "-t", str(rebuild.TEMPLATE), "--parameter", "image=x", "cr-platform-b"],
        ["stack", "delete", "--yes", "--wait", "cr-platform-b"]]


def test_the_floating_ip_and_the_management_port_move_to_the_new_vm_and_back_again_on_a_failed_hand_over():
    rebuild = rebuild_module()
    cloud = Cloud()

    moved = rebuild.takeover_of("cr-platform", "cr-platform-b", "fip-1", cloud)
    rebuild.take_over(moved, cloud)
    with pytest.raises(SystemExit, match="hand-over failed"):
        try:
            raise SystemExit("hand-over failed")
        except SystemExit as failed:
            rebuild.give_back(failed, moved, None, None, "cr-platform-b", cloud, cloud.sleep, cloud.clock)
            raise

    assert commands(cloud, ("server", "remove", "port"), ("server", "add", "port"), ("floating", "ip"),
                    ("stack", "delete")) == [
        ["server", "remove", "port", "server-of-cr-platform", "mgmt-port"],
        ["floating", "ip", "unset", "--port", "fip-1"],
        ["floating", "ip", "set", "--port", "port-of-cr-platform-b", "fip-1"],
        ["floating", "ip", "unset", "--port", "fip-1"],
        ["floating", "ip", "set", "--port", "port-of-cr-platform", "fip-1"],
        ["server", "add", "port", "server-of-cr-platform", "mgmt-port"],
        ["stack", "delete", "--yes", "--wait", "cr-platform-b"]]


class OldHost:
    target = "ubuntu@192.0.2.10"

    def __init__(self):
        self.ran = []

    def ssh(self, command, stdin=None, check=True):
        self.ran.append(command)
        return subprocess.CompletedProcess([], 0, b"", b"")


GATEWAY_TIMEOUT = b"HttpException: 504: Server Error for url: .../os-interface, 504 Gateway Time-out"


class Settling(Cloud):
    def __init__(self, attached_after_timeout, status="ACTIVE"):
        super().__init__()
        self.attached_after_timeout = attached_after_timeout
        self.holder = ""
        self.status = status
        self.now = 0.0

    def sleep(self, seconds):
        self.now += seconds

    def clock(self):
        return self.now

    def __call__(self, argv, stdin=None, check=True):
        if argv[1:4] == ["server", "add", "port"]:
            self.ran.append(argv)
            if self.attached_after_timeout:
                self.holder = argv[4]
            if check:
                raise SystemExit(f"openstack exited 1: {GATEWAY_TIMEOUT.decode()}")
            return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=GATEWAY_TIMEOUT)
        if argv[1:3] == ["port", "show"]:
            self.ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=f"{self.holder}\n".encode(), stderr=b"")
        if argv[1:3] == ["server", "show"]:
            self.ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, stdout=f"{self.status}\n".encode(), stderr=b"")
        if argv[1:3] == ["server", "start"]:
            self.status = "ACTIVE"
        return super().__call__(argv, stdin, check)


def moved_over(rebuild, cloud):
    moved = rebuild.takeover_of("cr-platform", "cr-platform-b", "fip-1", cloud)
    rebuild.take_over(moved, cloud)
    cloud.ran.clear()
    return moved


def failed_hand_over():
    try:
        raise SystemExit("platform-rebuild: cr-platform.service is not active on ubuntu@192.0.2.11")
    except SystemExit as failed:
        return failed


def test_a_management_port_whose_add_timed_out_but_settled_on_the_old_vm_counts_as_given_back(capsys):
    rebuild = rebuild_module()
    cloud = Settling(attached_after_timeout=True)
    old = OldHost()
    moved = moved_over(rebuild, cloud)

    rebuild.give_back(failed_hand_over(), moved, old, old, "cr-platform-b", cloud, cloud.sleep, cloud.clock)

    assert len(commands(cloud, ("server", "add", "port"))) == 1, "a port that already names the old VM is not added again"
    assert old.ran[-1] == rebuild.standing_writers("start")
    assert commands(cloud, ("stack", "delete")) == [["stack", "delete", "--yes", "--wait", "cr-platform-b"]]
    first = capsys.readouterr().out.splitlines()[0]
    assert "SystemExit: platform-rebuild: cr-platform.service is not active" in first, (
        "the failure that started the give-back is printed before any step of it")


def test_a_management_port_that_never_settles_still_starts_the_old_platform_and_deletes_the_new_stack():
    rebuild = rebuild_module()
    cloud = Settling(attached_after_timeout=False)
    old = OldHost()
    moved = moved_over(rebuild, cloud)

    with pytest.raises(SystemExit) as raised:
        rebuild.give_back(failed_hand_over(), moved, old, old, "cr-platform-b", cloud, cloud.sleep, cloud.clock)

    said = str(raised.value)
    assert said.index("cr-platform.service is not active") < said.index("give the management port back")
    assert "504 Gateway Time-out" in said
    assert "openstack server add port server-of-cr-platform mgmt-port" in said, "it says what to run by hand"
    assert "delete the new stack" not in said and "start the platform" not in said
    assert len(commands(cloud, ("server", "add", "port"))) == rebuild.ATTACH_TRIES
    assert commands(cloud, ("floating", "ip"))[-1] == ["floating", "ip", "set", "--port", "port-of-cr-platform", "fip-1"]
    assert old.ran[-1] == rebuild.standing_writers("start")
    assert commands(cloud, ("stack", "delete")) == [["stack", "delete", "--yes", "--wait", "cr-platform-b"]]


def test_the_old_vm_s_writer_the_platform_stops_and_starts_by_the_services_its_checkout_lists():
    rebuild = rebuild_module()
    compose = "sudo docker compose -f /opt/cr/compose.yaml"

    for action in ("stop", "start"):
        assert rebuild.standing_writers(action) == (
            f"{compose} {action} $({compose} config --services | grep -xE 'platform')"), (
            "the platform is the one service that writes the store since the refill service went on 2026-12-13")


def test_an_old_vm_left_shut_off_is_started_and_brings_every_container_up_again():
    rebuild = rebuild_module()
    cloud = Settling(attached_after_timeout=True, status="SHUTOFF")
    old = OldHost()
    moved = moved_over(rebuild, cloud)

    rebuild.give_back(failed_hand_over(), moved, old, old, "cr-platform-b", cloud, cloud.sleep, cloud.clock)

    assert commands(cloud, ("server", "start")) == [["server", "start", "server-of-cr-platform"]]
    assert old.ran == ["true", "cd /opt/cr && sudo docker compose -f /opt/cr/compose.yaml up -d"], (
        "a rebooted VM answers ssh first, then gets every service up, not only the two the replace stopped")
    assert commands(cloud, ("stack", "delete")) == [["stack", "delete", "--yes", "--wait", "cr-platform-b"]]


def test_the_old_stack_goes_last_and_the_floating_ip_is_set_on_the_new_vm_again_after_it():
    rebuild = rebuild_module()
    cloud = Cloud()
    moved = rebuild.takeover_of("cr-platform", "cr-platform-b", "fip-1", cloud)
    rebuild.take_over(moved, cloud)
    cloud.ran.clear()

    rebuild.retire("cr-platform", moved, cloud)

    assert commands(cloud, ("stack", "delete"), ("floating", "ip")) == [
        ["stack", "delete", "--yes", "--wait", "cr-platform"],
        ["floating", "ip", "set", "--port", "port-of-cr-platform-b", "fip-1"]]


class Replace:
    def __init__(self, monkeypatch, fails_at=None, also_fails=()):
        self.rebuild = rebuild_module()
        self.steps = []
        rebuild = self.rebuild
        cloud_settings = type("Settings", (), {"stack": "cr-platform", "repository": "r", "ref": "dev",
                                                "range_key": "~/range", "key_file": "~/key", "key_name": "k",
                                                "backups_keep": 1, "address": "192.0.2.10",
                                                "signed_in": type("In", (), {"password": "p"})()})()
        self.settings = cloud_settings

        def step(name, result=None):
            def called(*args, **kwargs):
                self.steps.append(name)
                if name == fails_at or name in also_fails:
                    raise SystemExit(f"{name} failed")
                return result
            return called

        for name, result in {
            "sign_in": None, "commit_of": "c", "refuse_unless_published": None, "ensure_keypair": None,
            "refuse_if_busy": None, "refuse_if_held": None, "start_platform": None, "keep_range_key": None,
            "carried_files": {}, "stop_writers": None, "start_writers": None, "back_up": Path("store.pgdump"),
            "store_to_restore": Path("store.pgdump"), "stack_arguments": [], "reserved_floating_ip": "fip-1",
            "create_beside": None, "hand_over": None, "wait_for_api": None, "retire": None,
            "takeover_of": rebuild.Takeover("old-server", "old-port", "new-port", "fip-1", "mgmt-port"),
            "take_over": None, "point_floating_ip": None, "reattach": None, "bring_back": False,
            "wake_writers": None, "delete_stack": None, "warm_role_images": None,
        }.items():
            monkeypatch.setattr(rebuild, name, step(name, result))
        monkeypatch.setattr(rebuild, "standing_name", lambda stack, run=None: "cr-platform")
        monkeypatch.setattr(rebuild, "stack_status", lambda stack, run=None: "CREATE_COMPLETE")
        monkeypatch.setattr(rebuild, "standing_address", lambda stack, status, run=None: "192.0.2.10")
        monkeypatch.setattr(rebuild, "address_of", lambda stack, run=None: "192.0.2.10")
        monkeypatch.setattr(rebuild, "holds_store", lambda old: rebuild.POSTGRES)
        monkeypatch.setattr(rebuild.Host, "wait", step("wait"))

    def run(self):
        return self.rebuild.rebuild(self.settings, {})


def test_a_replace_backs_up_a_quiet_store_makes_the_new_vm_beside_the_old_and_deletes_the_old_one_last(monkeypatch):
    replace = Replace(monkeypatch)

    replace.run()

    assert replace.steps.index("warm_role_images") < replace.steps.index("stop_writers"), (
        "the old platform keeps serving while the role images boot on Nova")
    assert replace.steps[replace.steps.index("stop_writers"):] == [
        "stop_writers", "back_up", "store_to_restore", "reserved_floating_ip", "stack_arguments", "create_beside",
        "takeover_of", "take_over", "wait", "hand_over", "wait_for_api", "retire"]


@pytest.mark.parametrize("fails_at", ["create_beside", "hand_over", "wait_for_api"])
def test_a_replace_that_fails_gives_the_old_platform_its_address_back_and_never_deletes_it(monkeypatch, fails_at):
    replace = Replace(monkeypatch, fails_at=fails_at)

    with pytest.raises(SystemExit, match=f"{fails_at} failed"):
        replace.run()

    after = replace.steps[replace.steps.index(fails_at) + 1:]
    assert "retire" not in replace.steps
    assert after == (["start_writers"] if fails_at == "create_beside"
                     else ["point_floating_ip", "reattach", "bring_back", "wake_writers", "delete_stack"])


def test_a_give_back_step_that_fails_does_not_stop_the_rest_and_the_error_names_the_first_failure(monkeypatch):
    replace = Replace(monkeypatch, fails_at="hand_over", also_fails=("reattach",))

    with pytest.raises(SystemExit) as raised:
        replace.run()

    assert replace.steps[replace.steps.index("hand_over") + 1:] == [
        "point_floating_ip", "reattach", "bring_back", "wake_writers", "delete_stack"]
    said = str(raised.value)
    assert said.index("hand_over failed") < said.index("give the management port back to the old VM: SystemExit: reattach failed")
