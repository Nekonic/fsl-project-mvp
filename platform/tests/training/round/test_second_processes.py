import json
import re
import subprocess
from io import StringIO
from pathlib import Path

import pytest
import yaml
from django.contrib.auth.management.commands import changepassword
from django.core.management import call_command

from sandbox import edge, slot_builds
from sandbox import service as sandbox
from tests.seams.test_imports import modules, targets
from training.defence import rules
from training.round import allocation as allocations
from training.round import deadlines

REPO = Path(__file__).resolve().parents[4]
PLATFORM = REPO / "platform"
IMPORTS_NO_LOCK = {
    "migrate": ("platform/entrypoint.sh", tuple(path for path in modules() if "/migrations/" in path)),
    "set_up_elasticsearch": ("platform/entrypoint.sh", ("telemetry/management/commands/set_up_elasticsearch.py",)),
    "sandbox.kibana": ("platform/entrypoint.sh", ("sandbox/kibana.py",)),
    "sandbox.jump": ("platform/entrypoint.sh", ("sandbox/jump.py",)),
    "terminal_shell.py": ("platform/vm-terminal.sh", ("terminal_shell.py",)),
    "remove_scratch_wargame": ("docs/WARGAME-GUIDE.md", ("training/management/commands/remove_scratch_wargame.py",)),
}
RUN_HERE = {
    "hand_out_certificate": ("deploy/openstack/platform.yaml", (), "handed the site certificate to slots: 1, 2"),
    "run_on_role": ("test/range.py", ("kali", json.dumps(["true"]), "--slot", "1"), "cr.platform.answer="),
    "prune": ("bin/prune", (), "pruned 1 closed allocation(s)"),
    "changepassword": ("docs/OPENSTACK.md", ("learner",), "changed successfully"),
    "spectacular": ("bin/verify", (), "openapi:"),
}
LOCKS = {"sandbox/service.py", "training/defence/rules.py", "sandbox/slot_builds.py"}
MANAGE = re.compile(r"manage\.py\"?,?\s+\"?([a-z_]+)")
MODULE = re.compile(r"python3?\"?,?\s+\"?-m\"?,?\s+\"?([a-z_][\w.]*)")
SCRIPT = re.compile(r"python3?\"?,?\s+\"?(?:\$\w+/)?(\w+)\.py\b")
HISTORY = ("DECISIONS.md", "STATE.md")


def started_in(path: Path) -> set[str]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if path.suffix == ".md":
        lines = [line for line in lines if "cr-platform" in line]
    return {name for line in lines for name in (*MANAGE.findall(line), *MODULE.findall(line),
                                                *(f"{name}.py" for name in SCRIPT.findall(line) if name != "manage"))}


def started_processes() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in (*PLATFORM.glob("*.sh"), REPO / "deploy/openstack/platform.yaml", REPO / "test/range.py",
                 REPO / "compose.yaml", *(path for path in (REPO / "bin").iterdir() if path.is_file()),
                 *(path for path in (REPO / "docs").glob("*.md") if path.name not in HISTORY)):
        for name in started_in(path):
            found.setdefault(name, set()).add(str(path.relative_to(REPO)))
    for command in PLATFORM.glob("*/management/commands/[a-z]*.py"):
        found.setdefault(command.stem, set()).add(str(command.relative_to(REPO)))
    return found


def test_every_process_beside_the_serving_one_is_known_here():
    services = yaml.safe_load((REPO / "compose.yaml").read_text(encoding="utf-8"))["services"]
    images = {name: service for name, service in services.items() if "/cr-platform:" in str(service.get("image"))}
    found, known = started_processes(), {**IMPORTS_NO_LOCK, **RUN_HERE}

    assert sorted(found) == sorted(known), (
        "the slot choice, an engine's hold and the slot-build file's guard are locks of the serving process only: "
        "check that a new process takes none of them and add it to a table of this file")
    assert [name for name, (where, *_) in known.items() if where not in found[name]] == []
    assert list(images) == ["platform", "data"] and not {"command", "entrypoint"} & set(images["platform"])
    assert (images["data"]["entrypoint"], images["data"]["profiles"]) == (["true"], ["data"]), "data serves nothing"


@pytest.mark.parametrize("name", IMPORTS_NO_LOCK)
def test_a_process_that_imports_no_module_with_a_lock_takes_none(name):
    everything, seen, waiting = set(modules()), set(), list(IMPORTS_NO_LOCK[name][1])
    while waiting:
        path = waiting.pop()
        if path not in seen:
            seen.add(path)
            waiting.extend(targets(path) & everything)

    assert seen and not seen & LOCKS


@pytest.mark.parametrize("name", RUN_HERE)
def test_a_process_that_could_take_a_lock_of_the_serving_process_takes_none(name, cloud, allocation, settings,
                                                                            monkeypatch, tmp_path):
    _, argv, said = RUN_HERE[name]
    monkeypatch.setenv("CR_RANGE_TLS_DIR", str(tmp_path))
    if name == "hand_out_certificate":
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=renewed",
                        "-keyout", str(tmp_path / edge.KEY), "-out", str(tmp_path / edge.CHAIN)],
                       capture_output=True, check=True, timeout=60)
    if name == "prune":
        allocations.close_allocation(allocation)
        settings.RETAIN_CLOSED_MINUTES = 0
    entered = []

    def tripped(*given, **named):
        entered.append(given)
        raise AssertionError("a second process took a lock of the serving process")

    monkeypatch.setattr(changepassword.Command, "_get_pass", lambda self, prompt="": "a-long-unusual-passphrase-42")
    monkeypatch.setattr(sandbox, "_handed_out", {})
    monkeypatch.setattr(sandbox.Choosing, "__enter__", tripped)
    monkeypatch.setattr(rules, "engine_held", tripped)
    monkeypatch.setattr(slot_builds, "_guarded", tripped)
    monkeypatch.setattr(deadlines, "handlers", {})
    printed = StringIO()

    call_command(name, *argv, stdout=printed)

    assert entered == [] and said in printed.getvalue()
