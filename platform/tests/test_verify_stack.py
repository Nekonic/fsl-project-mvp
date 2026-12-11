import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RESTART = "compose restart platform"


def executable(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "checkout"
    (root / "platform").mkdir(parents=True)
    (root / "bin").mkdir()
    shutil.copy(ROOT / "bin/verify", root / "bin/verify")
    executable(root / ".venv/bin/python", "exit 0\n")
    return root.resolve()


@pytest.fixture
def verify_against(tmp_path, checkout):
    calls = tmp_path / "docker-calls"

    def run(inspect):
        executable(
            tmp_path / "tools/docker",
            f'echo "$*" >> "{calls}"\n'
            f'case "$1" in inspect) {inspect} ;; *) exit 1 ;; esac\n',
        )
        done = subprocess.run(
            [str(checkout / "bin/verify")],
            capture_output=True, text=True, timeout=60,
            env={**os.environ, "CR_FINAL_CHECK": "1", "PATH": f"{tmp_path / 'tools'}:/usr/bin:/bin"},
        )
        return done, calls.read_text() if calls.exists() else ""

    return run


@pytest.mark.parametrize("owner", ["elsewhere", "this checkout"])
def test_only_a_stack_brought_up_from_this_checkout_is_restarted(tmp_path, checkout, verify_against, owner):
    elsewhere = tmp_path / "someone-elses-worktree"
    elsewhere.mkdir()
    brought_up = checkout if owner == "this checkout" else elsewhere

    done, docker = verify_against(f'echo "{brought_up}"')

    assert (RESTART in docker) == (brought_up == checkout), (
        f"compose project cr belongs to whichever checkout last ran up, so "
        f"restarting another tree's stack makes acceptance test that tree's "
        f"code while saying it tested this one. docker was called with:\n{docker}\n{done.stdout}"
    )
    if brought_up == elsewhere:
        assert done.returncode == 1 and str(elsewhere) in done.stdout, done.stdout



FAILING_PLAY = """LISTENERS = []


def play(wargame):
    raise RuntimeError("no slot came free for board")
"""

READY_PLAY = """from types import SimpleNamespace

LISTENERS = []


def play(wargame):
    return SimpleNamespace(allocation=5)


def sensor_runs_the_declared_rules(played):
    return "ok"


def close(played):
    return SimpleNamespace(ok=True, text="")
"""


@pytest.mark.parametrize("plays, accepted", [(FAILING_PLAY, False), (READY_PLAY, True)], ids=["no-slot", "target-up"])
def test_acceptance_starts_only_after_the_warm_up_round_found_the_target_up(tmp_path, checkout, plays, accepted):
    acceptance = tmp_path / "acceptance-ran"
    executable(checkout / ".venv/bin/python",
               f'case "$1" in -) exec "{sys.executable}" "$@" ;; bin/acceptance) touch "{acceptance}" ;; esac\n'
               "exit 0\n")
    (checkout / "test").mkdir()
    (checkout / "test/plays.py").write_text(plays)
    executable(tmp_path / "tools/docker", f'case "$1" in inspect) echo "{checkout}" ;; esac\nexit 0\n')
    executable(tmp_path / "tools/curl", "exit 0\n")

    done = subprocess.run([str(checkout / "bin/verify")], capture_output=True, text=True, timeout=60, cwd=checkout,
                          env={**os.environ, "CR_FINAL_CHECK": "1", "PATH": f"{tmp_path / 'tools'}:/usr/bin:/bin"})

    assert acceptance.exists() == accepted, done.stdout + done.stderr
    if not accepted:
        assert done.returncode == 1
        assert "no allocation got a slot" in done.stdout and "no slot came free for board" in done.stderr


@pytest.mark.parametrize("argv", [[], ["--fast"]], ids=["full", "fast"])
def test_the_long_runs_refuse_to_start_unless_it_is_the_final_check(tmp_path, checkout, argv):
    calls = tmp_path / "docker-calls"
    executable(tmp_path / "tools/docker", f'echo "$*" >> "{calls}"\nexit 0\n')
    environment = {key: value for key, value in os.environ.items() if key != "CR_FINAL_CHECK"}

    done = subprocess.run([str(checkout / "bin/verify"), *argv], capture_output=True, text=True, timeout=60,
                          cwd=checkout, env={**environment, "PATH": f"{tmp_path / 'tools'}:/usr/bin:/bin"})

    assert done.returncode == 2 and "CR_FINAL_CHECK=1" in done.stdout, done.stdout + done.stderr
    assert not calls.exists()


EXPORTED_SCHEMA = "openapi: 3.0.3\ninfo:\n  title: exported\n"
CHANGED_PYTHON = f"""while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan) printf 'unit some\\nunit-file tests/test_x.py\\nacceptance none\\nfront no\\n' > "$2" ;;
    --file) printf '{EXPORTED_SCHEMA.replace(chr(10), chr(92) + 'n')}' > "$2" ;;
    -m) echo "1 passed" ;;
  esac
  shift
done
exit 0
"""


def git_in(root, *argv):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *argv], cwd=root,
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def changed_checkout(tmp_path):
    root = (tmp_path / "checkout").resolve()
    for path, text in {"openapi/schema.yaml": EXPORTED_SCHEMA, "platform/tests/test_x.py": "",
                       ".gitignore": ".venv\n"}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    (root / "bin").mkdir()
    shutil.copy(ROOT / "bin/verify", root / "bin/verify")
    executable(root / ".venv/bin/python", CHANGED_PYTHON)
    (root / "front/node_modules").mkdir(parents=True)
    git_in(root, "init", "-q")
    git_in(root, "add", "-A")
    git_in(root, "commit", "-qm", "start")
    git_in(root, "update-ref", "refs/remotes/origin/dev", "HEAD")
    for tool in ("npm", "npx"):
        executable(tmp_path / "tools" / tool, "exit 0\n")
    return root


def verify_changed(tmp_path, root, *argv):
    return subprocess.run([str(root / "bin/verify"), "--changed", *argv], capture_output=True, text=True, timeout=60,
                          cwd=root, env={**os.environ, "PATH": f"{tmp_path / 'tools'}:/usr/bin:/bin",
                                         "CR_VERIFIED_TREES": str(tmp_path / "verified-trees.txt")})


def test_a_committed_schema_the_code_no_longer_exports_fails_the_run(tmp_path, changed_checkout):
    fresh = verify_changed(tmp_path, changed_checkout)
    assert fresh.returncode == 0, fresh.stdout + fresh.stderr

    (changed_checkout / "openapi/schema.yaml").write_text(EXPORTED_SCHEMA.replace("exported", "stale"))
    git_in(changed_checkout, "commit", "-qam", "a stale schema")
    stale = verify_changed(tmp_path, changed_checkout)

    assert stale.returncode == 1 and "openapi/schema.yaml was stale" in stale.stdout, (
        "the export used to be written over the committed file before the schema test read it, so a stale "
        "committed schema passed CI, the pre-push check and the release's fast check\n" + stale.stdout)
    assert (changed_checkout / "openapi/schema.yaml").read_text() == EXPORTED_SCHEMA, (
        "a local run still leaves the fresh export in the working tree to commit")


def recorded(tmp_path):
    record = tmp_path / "verified-trees.txt"
    return record.read_text().splitlines() if record.exists() else []


def test_a_run_with_an_untracked_file_records_no_tree(tmp_path, changed_checkout):
    clean = verify_changed(tmp_path, changed_checkout)
    assert clean.returncode == 0 and len(recorded(tmp_path)) == 1, clean.stdout + clean.stderr

    (changed_checkout / "platform/tests/test_extra.py").write_text("def test_extra():\n    pass\n")
    untracked = verify_changed(tmp_path, changed_checkout)

    assert untracked.returncode == 0, untracked.stdout + untracked.stderr
    assert len(recorded(tmp_path)) == 1, (
        "an untracked file took part in the run but is not in HEAD's tree, so that tree was not what passed")


def test_a_tree_is_recorded_with_the_base_its_change_was_read_from_and_only_from_origin_dev(tmp_path, changed_checkout):
    base = git_in(changed_checkout, "rev-parse", "origin/dev")
    (changed_checkout / "platform/tests/test_x.py").write_text("def test_x():\n    pass\n")
    git_in(changed_checkout, "commit", "-qam", "a change")
    tree = git_in(changed_checkout, "rev-parse", "HEAD^{tree}")

    nothing_changed = verify_changed(tmp_path, changed_checkout, "HEAD")
    assert nothing_changed.returncode == 0, nothing_changed.stdout + nothing_changed.stderr
    assert recorded(tmp_path) == [], (
        "bin/verify --changed HEAD reads no change and runs no test, yet it whitelisted the tree for pre-push")

    since_origin_dev = verify_changed(tmp_path, changed_checkout)
    assert since_origin_dev.returncode == 0, since_origin_dev.stdout + since_origin_dev.stderr
    assert recorded(tmp_path) == [f"{base} {tree}"]
