import json
import re
import subprocess
from datetime import timedelta
from io import StringIO
from pathlib import Path

import pytest
import yaml
from django.contrib.auth.management.commands import changepassword
from django.core.management import call_command
from django.utils import timezone

from sandbox import edge, slot_builds
from sandbox import service as sandbox
from tests.seams.test_imports import modules, targets
from tests.training.round.conftest import pvp
from training.defence import rules
from training.models import Allocation
from training.round import allocation as allocations
from training.round import deadlines
from training.round import lifecycle

REPO = Path(__file__).resolve().parents[4]
PLATFORM = REPO / "platform"
SECOND_PROCESSES = {
    "migrate": "platform/entrypoint.sh",
    "vpn_relay": "platform/entrypoint.sh",
    "set_up_elasticsearch": "platform/entrypoint.sh",
    "sandbox.kibana": "platform/entrypoint.sh",
    "sandbox.jump": "platform/entrypoint.sh",
    "terminal_shell.py": "platform/vm-terminal.sh",
    "hand_out_certificate": "deploy/openstack/platform.yaml",
    "run_on_role": "test/range.py",
    "prune": "bin/prune",
    "remove_scratch_wargame": "docs/WARGAME-GUIDE.md",
    "changepassword": "docs/OPENSTACK.md",
    "spectacular": "bin/verify",
}
LOCKS = ("sandbox/service.py", "training/defence/rules.py", "sandbox/slot_builds.py")
MANAGE = re.compile(r"manage\.py\"?,?\s+\"?([a-z_]+)")
MODULE = re.compile(r"python3?\"?,?\s+\"?-m\"?,?\s+\"?([a-z_][\w.]*)")
SCRIPT = re.compile(r"python3?\"?,?\s+\"?(?:\$\w+/)?(\w+)\.py\b")
HISTORY = ("docs/DECISIONS.md", "docs/STATE.md")


def launchers() -> list[Path]:
    return sorted({*PLATFORM.glob("*.sh"), REPO / "deploy/openstack/platform.yaml", REPO / "test/range.py",
                   REPO / "compose.yaml",
                   *(path for path in (REPO / "bin").iterdir() if path.is_file()),
                   *(path for path in (REPO / "docs").glob("*.md") if str(path.relative_to(REPO)) not in HISTORY)})


def started_in(path: Path) -> set[str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if path.suffix == ".md":
        lines = [line for line in lines if "cr-platform" in line]
    found = set()
    for line in lines:
        found |= set(MANAGE.findall(line)) | set(MODULE.findall(line))
        found |= {f"{name}.py" for name in SCRIPT.findall(line) if name != "manage"}
    return found


def launched() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in launchers():
        for name in started_in(path):
            found.setdefault(name, set()).add(str(path.relative_to(REPO)))
    for command in PLATFORM.glob("*/management/commands/*.py"):
        if command.stem != "__init__":
            found.setdefault(command.stem, set()).add(str(command.relative_to(REPO)))
    return found


def test_every_process_beside_the_serving_one_is_on_the_closed_list():
    found = launched()

    assert sorted(found) == sorted(SECOND_PROCESSES), (
        "a process beside the platform's serving process joined or left: the slot choice, an engine's hold and the "
        "slot-build file's guard are locks of the serving process only, so check that the new one takes none of "
        "them, add it to SECOND_PROCESSES and to the DECISIONS line, and test it below")
    assert {name: where for name, where in SECOND_PROCESSES.items() if where not in found[name]} == {}


def test_only_the_platform_service_runs_the_platform_image_and_with_the_image_s_own_entrypoint():
    services = yaml.safe_load((REPO / "compose.yaml").read_text(encoding="utf-8"))["services"]
    running = {name: service for name, service in services.items() if "/cr-platform:" in str(service.get("image"))}

    assert list(running) == ["platform"], "a second container of the platform image is a second process: list it"
    assert not {"command", "entrypoint"} & set(running["platform"])


def test_the_launch_scan_sees_each_way_a_process_is_started(tmp_path):
    script = tmp_path / "start.sh"
    script.write_text('python manage.py migrate --noinput\npython -m sandbox.jump > x\n'
                      'found=$(python "$app/terminal_shell.py" "$side")\n'
                      'argv = ["docker", "exec", c, "python", "manage.py", "prune"]\n'
                      'python -c "import secrets"\n')

    assert started_in(script) == {"migrate", "sandbox.jump", "terminal_shell.py", "prune"}


def reached(starts) -> set[str]:
    everything, seen, waiting = set(modules()), set(), list(starts)
    while waiting:
        path = waiting.pop()
        if path not in seen:
            seen.add(path)
            waiting.extend(targets(path) & everything)
    return seen


IMPORTS_NO_LOCK = {
    "migrate": tuple(path for path in modules() if "/migrations/" in path),
    "vpn_relay": ("users/management/commands/vpn_relay.py",),
    "set_up_elasticsearch": ("telemetry/management/commands/set_up_elasticsearch.py",),
    "sandbox.kibana": ("sandbox/kibana.py",),
    "sandbox.jump": ("sandbox/jump.py",),
    "terminal_shell.py": ("terminal_shell.py",),
    "remove_scratch_wargame": ("training/management/commands/remove_scratch_wargame.py",),
}
RUN_HERE = ("hand_out_certificate", "run_on_role", "prune", "changepassword", "spectacular")


def test_each_second_process_is_read_for_its_imports_or_run_here():
    assert sorted([*IMPORTS_NO_LOCK, *RUN_HERE]) == sorted(SECOND_PROCESSES)


@pytest.mark.parametrize("name", sorted(IMPORTS_NO_LOCK))
def test_a_second_process_that_imports_none_of_the_locks_cannot_take_one(name):
    assert IMPORTS_NO_LOCK[name]
    assert sorted(reached(IMPORTS_NO_LOCK[name]) & set(LOCKS)) == [], (
        f"{name} now reaches a module that holds a lock of the serving process: run it here instead")


def tripwires(monkeypatch) -> list[str]:
    entered: list[str] = []

    def tripped(name):
        def entering(*args, **named):
            entered.append(name)
            raise AssertionError(f"a second process entered {name}")
        return entering

    monkeypatch.setattr(sandbox.Choosing, "__enter__", tripped("the slot choice"))
    monkeypatch.setattr(rules, "engine_held", tripped("an engine's hold"))
    monkeypatch.setattr(slot_builds, "_guarded", tripped("the slot-build file's guard"))
    monkeypatch.setattr(deadlines, "handlers", {})
    return entered


def run(*argv) -> str:
    said = StringIO()
    call_command(*argv, stdout=said)
    return said.getvalue()


def test_handing_out_the_site_certificate_takes_none_of_the_serving_process_s_locks(cloud, monkeypatch, tmp_path):
    monkeypatch.setenv("CR_RANGE_TLS_DIR", str(tmp_path))
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=renewed",
                    "-keyout", str(tmp_path / edge.KEY), "-out", str(tmp_path / edge.CHAIN)],
                   capture_output=True, check=True, timeout=60)
    sandbox._handed_out.clear()
    entered = tripwires(monkeypatch)

    said = run("hand_out_certificate")

    sandbox._handed_out.clear()
    assert entered == []
    assert "handed the site certificate to slots: 1, 2" in said


def test_running_a_command_on_a_range_s_box_takes_none_of_the_serving_process_s_locks(cloud, allocation, monkeypatch):
    entered = tripwires(monkeypatch)

    by_slot = run("run_on_role", "kali", json.dumps(["true"]), "--slot", str(allocation.slot))
    by_allocation = run("run_on_role", "kali", json.dumps(["true"]), "--allocation", str(allocation.pk))

    assert entered == []
    assert by_slot.startswith("cr.platform.answer=") and by_allocation.startswith("cr.platform.answer=")


def test_pruning_closed_allocations_takes_none_of_the_serving_process_s_locks(
        cloud, allocation, learner, other, settings, monkeypatch):
    found = lifecycle.start_round(pvp(allocation, other, learner))
    lifecycle.end_round(found, "ended_by_operator")
    allocations.close_allocation(allocation)
    settings.RETAIN_CLOSED_MINUTES = 0
    Allocation.objects.filter(pk=allocation.pk).update(closed=timezone.now() - timedelta(minutes=5))
    entered = tripwires(monkeypatch)

    said = run("prune")

    assert entered == []
    assert "pruned 1 closed allocation(s)" in said


def test_changing_a_password_by_hand_takes_none_of_the_serving_process_s_locks(cloud, learner, monkeypatch):
    monkeypatch.setattr(changepassword.Command, "_get_pass", lambda self, prompt="": "a-long-unusual-passphrase-42")
    entered = tripwires(monkeypatch)

    said = run("changepassword", learner.username)

    assert entered == []
    assert "changed successfully" in said


def test_exporting_the_schema_takes_none_of_the_serving_process_s_locks(cloud, monkeypatch, tmp_path):
    entered = tripwires(monkeypatch)

    call_command("spectacular", "--file", str(tmp_path / "schema.yaml"))

    assert entered == []
    assert (tmp_path / "schema.yaml").read_text().startswith("openapi:")


def test_the_slot_choice_and_the_slot_build_file_hold_this_process_only_and_leave_no_lock_file(cloud, allocation):
    kept = sandbox.store()

    with allocations.choosing, allocations.filling:
        slot_builds.release(kept, allocation.slot)

    assert sorted(path.name for path in kept.directory.iterdir() if path.name.endswith(".lock")) == [], (
        "user-orders #242 7b: the slot choice and the slot-build file took a file lock across processes, which no "
        "second process takes")
