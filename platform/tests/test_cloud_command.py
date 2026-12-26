import importlib.util
import itertools
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest

from bots import tools

ROOT = Path(__file__).resolve().parents[2]
COMMAND = ROOT / "bin/cloud"
UNCHECKED = {"number": 1, "check_result": None}
FAILED = {"number": 1, "check_result": {"state": "failed", "lines": []}}
PASSED = {"number": 1, "check_result": {"state": "passed", "lines": []}}
PASSED_BY_THE_IMPORT = {"number": 1, "check_result": {"passed_by": "import"}}


@pytest.fixture(scope="module")
def operations():
    return tools.operation_entries(tools.contract())


@pytest.fixture(scope="module")
def command():
    clock = SimpleNamespace(**{**vars(time), "sleep": lambda seconds: None, "monotonic": itertools.count().__next__})
    with pytest.MonkeyPatch.context() as loading:
        loading.setitem(sys.modules, "time", clock)
        loader = SourceFileLoader("cr_cloud_command", str(COMMAND))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
    return module


@pytest.fixture
def stored(command, operations, monkeypatch):
    def make(wargames=(), *troubles):
        platform = Stored(command, operations, wargames, troubles)
        monkeypatch.setattr(command, "Platform", lambda address: platform)
        return platform

    monkeypatch.setattr(command.rebuild, "load", lambda args: (SimpleNamespace(stack="cr-platform"), {}))
    monkeypatch.setattr(command.rebuild, "sign_in", lambda environment: None)
    monkeypatch.setattr(command.rebuild, "standing_name", lambda stack: stack)
    monkeypatch.setattr(command.rebuild, "working_address", lambda stack: "203.0.113.7")
    monkeypatch.setattr(command.rebuild, "resume", lambda cloud, environment, address, interrupt: None)
    return make


class Stored:
    def __init__(self, command, operations, wargames, troubles):
        self.command, self.operations, self.troubles = command, operations, set(troubles)
        self.wargames = {one["id"]: {"version": None, "passed_version": None, **one} for one in wargames}
        self.changes, self.imports, self.running = [], 0, set()
        self.fabric = self.pool = "none"
        self.leftovers, self.kept_ready, self.building = ["srv-of-an-earlier-range"], 1, 2

    def __call__(self, verb, path):
        return self.operation(self.command.RANGE_CALLS[(verb, path)])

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
        return 200, {"slots": [{"slot": number, "refill": {"state": state, "reason": "the stack failed"}}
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


def test_up_on_a_new_store_imports_the_examples_checks_them_and_fills_the_pool_until_every_slot_stands(command, stored):
    platform = stored()

    command.main(["up"])

    assert {name: one["passed_version"] for name, one in platform.wargames.items()} == {"w1": 1, "w2": 1}
    assert (platform.fabric, platform.leftovers, platform.pool) == ("built", [], "standing")


@pytest.mark.parametrize("held, imported", [
    ([], ["staff_wargame_import", "staff_wargame_import"]),
    ([{"id": "w1"}, {"id": "w2"}], ["staff_wargame_import w1", "staff_wargame_import w2"]),
    ([{"id": "w1", "version": PASSED, "passed_version": 1}, {"id": "w2"}], []),
    ([{"id": "w1", "deleted": "2026-12-09T00:00:00Z"}], []),
], ids=["new-store", "kept-from-before-versions", "holds-a-version", "staff-deleted-every-wargame"])
def test_the_examples_are_imported_only_into_a_store_that_never_held_a_wargame_version(command, stored, held, imported):
    platform = stored(held)

    command.import_examples(platform)

    assert platform.changes == imported


@pytest.mark.parametrize("cut", ["import refused", "answer lost"])
def test_an_example_import_cut_short_is_taken_back_so_the_next_up_imports_every_example(command, stored, cut):
    platform = stored([], cut)

    with pytest.raises(SystemExit, match="importing w2 answered 0.*deleted again"):
        command.import_examples(platform)

    assert platform.wargames == {} and command.import_examples(platform) == ["w1", "w2"]


def test_up_checks_the_examples_with_no_passed_version_and_leaves_the_staff_s_own_drafts_alone(command, stored):
    platform = stored([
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
def test_an_up_that_cannot_go_on_stops_with_the_reason(command, stored, troubles, said):
    stored([], *troubles)

    with pytest.raises(SystemExit, match=said):
        command.main(["up"])


def test_with_no_range_kept_ready_up_waits_for_no_build(command, stored):
    platform = stored()
    platform.kept_ready = 0

    command.main(["up"])

    assert platform.pool == "building"


def test_a_range_is_taken_down_slots_first_and_the_platform_after_it(command, stored):
    ran = []

    def run(argv, check=True):
        ran.append(argv)
        return SimpleNamespace(returncode=1, stdout=b"")

    platform = stored()
    command.take_down(platform, "cr-platform", run)
    refusing = stored([], "pool refused")
    with pytest.raises(SystemExit, match="range_unavailable"):
        command.take_down(refusing, "another-platform", run)

    assert (platform.pool, platform.fabric) == ("none", "none")
    assert [argv[-1] for argv in ran if "delete" in argv] == ["cr-platform"]


def test_a_branch_a_tag_and_a_commit_each_name_one_commit_and_any_other_ref_stops_before_anything_changes(
        command, tmp_path):
    def git(*argv):
        return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=player", "-c", "user.email=player@example.org",
                               *argv], check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "dev")
    git("commit", "-q", "--allow-empty", "-m", "first")
    first = git("rev-parse", "HEAD")
    git("tag", "light")
    git("tag", "-a", "v1.0.0", "-m", "a version")
    git("commit", "-q", "--allow-empty", "-m", "second")

    found = {ref: command.rebuild.commit_of(str(tmp_path), ref) for ref in ("dev", "light", "v1.0.0", first)}

    assert found == {"dev": git("rev-parse", "HEAD"), "light": first, "v1.0.0": first, first: first}
    for unknown in ("v9.9.9", first[:8], "0" * 40):
        with pytest.raises(SystemExit, match="gives no branch, tag or 40-digit commit"):
            command.rebuild.commit_of(str(tmp_path), unknown)


def test_init_refuses_a_cloud_yaml_its_values_would_break_and_leaves_the_file_as_it_was(command, tmp_path):
    path, text = tmp_path / "cloud.yaml", "cloud: fsl-range\ncompute: {flavors: {platform: m1.large}}\n"
    path.write_text(text)

    with pytest.raises(SystemExit, match="write compute.flavors .* in block style"):
        command.write_cloud_yaml(path, text, {("compute", "flavors", "platform"): "m1.xlarge"})

    assert path.read_text() == text
