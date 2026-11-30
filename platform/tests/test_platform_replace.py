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

    moved = rebuild.take_over("cr-platform", "cr-platform-b", "fip-1", cloud)
    rebuild.give_back(moved, cloud)

    assert commands(cloud, ("server", "remove", "port"), ("server", "add", "port"), ("floating", "ip")) == [
        ["server", "remove", "port", "server-of-cr-platform", "mgmt-port"],
        ["floating", "ip", "unset", "--port", "fip-1"],
        ["floating", "ip", "set", "--port", "port-of-cr-platform-b", "fip-1"],
        ["floating", "ip", "unset", "--port", "fip-1"],
        ["floating", "ip", "set", "--port", "port-of-cr-platform", "fip-1"],
        ["server", "add", "port", "server-of-cr-platform", "mgmt-port"]]
    assert not commands(cloud, ("stack", "delete"))


def test_the_old_stack_goes_last_and_the_floating_ip_is_set_on_the_new_vm_again_after_it():
    rebuild = rebuild_module()
    cloud = Cloud()
    moved = rebuild.take_over("cr-platform", "cr-platform-b", "fip-1", cloud)
    cloud.ran.clear()

    rebuild.retire("cr-platform", moved, cloud)

    assert commands(cloud, ("stack", "delete"), ("floating", "ip")) == [
        ["stack", "delete", "--yes", "--wait", "cr-platform"],
        ["floating", "ip", "set", "--port", "port-of-cr-platform-b", "fip-1"]]


class Replace:
    def __init__(self, monkeypatch, fails_at=None):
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
                if name == fails_at:
                    raise SystemExit(f"{name} failed")
                return result
            return called

        for name, result in {
            "sign_in": None, "commit_of": "c", "refuse_unless_published": None, "ensure_keypair": None,
            "refuse_if_busy": None, "refuse_if_held": None, "start_platform": None, "keep_range_key": None,
            "carried_files": {}, "stop_writers": None, "start_writers": None, "back_up": Path("store.pgdump"),
            "store_to_restore": Path("store.pgdump"), "stack_arguments": [], "reserved_floating_ip": "fip-1",
            "create_beside": None, "take_over": "moved", "give_back": None, "hand_over": None,
            "wait_for_api": None, "delete_stack": None, "retire": None,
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

    assert replace.steps[replace.steps.index("stop_writers"):] == [
        "stop_writers", "back_up", "store_to_restore", "reserved_floating_ip", "stack_arguments", "create_beside",
        "take_over", "wait", "hand_over", "wait_for_api", "retire"]


@pytest.mark.parametrize("fails_at", ["create_beside", "hand_over", "wait_for_api"])
def test_a_replace_that_fails_gives_the_old_platform_its_address_back_and_never_deletes_it(monkeypatch, fails_at):
    replace = Replace(monkeypatch, fails_at=fails_at)

    with pytest.raises(SystemExit, match=f"{fails_at} failed"):
        replace.run()

    after = replace.steps[replace.steps.index(fails_at) + 1:]
    assert "retire" not in replace.steps
    assert after == (["start_writers"] if fails_at == "create_beside"
                     else ["give_back", "start_writers", "delete_stack"])
