import json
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
    raise RuntimeError("no slot came free for w1")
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
        assert "no allocation got a slot" in done.stdout and "no slot came free for w1" in done.stderr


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
CHANGED_PYTHON = f"""[ "$1" = - ] && exec "{sys.executable}" "$@"
while [ "$#" -gt 0 ]; do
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


def outside_environment():
    return {key: value for key, value in os.environ.items() if not key.startswith("CR_UNIT_")}


def verify_changed(tmp_path, root, *argv):
    return subprocess.run([str(root / "bin/verify"), "--changed", *argv], capture_output=True, text=True, timeout=60,
                          cwd=root, env={**outside_environment(), "PATH": f"{tmp_path / 'tools'}:/usr/bin:/bin",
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


POOL_PYTHON = f"""#!{sys.executable}
import json
import os
import sys
from pathlib import Path

argv = sys.argv[1:]
if argv[:1] == ["-"]:
    os.execv("{sys.executable}", ["{sys.executable}", *argv])
if "--plan" in argv:
    Path(argv[argv.index("--plan") + 1]).write_text(os.environ["POOL_PLAN"])
if "--file" in argv:
    Path(argv[argv.index("--file") + 1]).write_text({EXPORTED_SCHEMA!r})
if argv[:2] == ["-m", "pytest"]:
    files = [word for word in argv if word.startswith("tests/")]
    with open(os.environ["POOL_RUNS"], "a") as runs:
        runs.write(json.dumps(files) + "\\n")
    failing = [name for name in files if name in os.environ.get("POOL_FAILING", "").split()]
    for word in argv:
        if word.startswith("--junitxml="):
            cases = "".join(f'<testcase classname="{{name[:-3].replace("/", ".")}}" name="t" time="1.5"/>'
                            for name in files)
            Path(word.split("=", 1)[1]).write_text(f"<testsuites><testsuite>{{cases}}</testsuite></testsuites>")
    for name in failing:
        print(f"FAILED {{name}}::test_one - assert 0")
    print(f"{{len(failing)}} failed" if failing else f"{{len(files)}} passed in 0.01s")
    sys.exit(1 if failing else 0)
"""
POOL_FILES = ("tests/domain/test_rules.py", "tests/test_heavy.py", "tests/test_b.py", "tests/test_c.py",
              "tests/test_d.py", "tests/test_new.py")


@pytest.fixture
def pool_checkout(tmp_path, changed_checkout):
    (changed_checkout / ".venv/bin/python").write_text(POOL_PYTHON)
    (changed_checkout / "platform/tests/durations.json").write_text(json.dumps(
        {"tests/test_heavy.py": 30, "tests/test_b.py": 10, "tests/test_c.py": 10, "tests/test_d.py": 10,
         "tests/test_gone.py": 99}))
    for name in POOL_FILES:
        (changed_checkout / "platform" / name).parent.mkdir(parents=True, exist_ok=True)
        (changed_checkout / "platform" / name).write_text("")
    git_in(changed_checkout, "add", "-A")
    git_in(changed_checkout, "commit", "-qm", "pool")
    plan = "unit some\n" + "".join(f"unit-file {name}\n" for name in POOL_FILES) + "acceptance none\nfront no\n"
    return changed_checkout, {"POOL_PLAN": plan, "POOL_RUNS": str(tmp_path / "runs"), "CR_UNIT_JOBS": "2"}


def pool_run(tmp_path, root, environment):
    return subprocess.run([str(root / "bin/verify"), "--changed"], capture_output=True, text=True, timeout=60,
                          cwd=root, env={**outside_environment(), **environment,
                                         "PATH": f"{tmp_path / 'tools'}:/usr/bin:/bin",
                                         "CR_VERIFIED_TREES": str(tmp_path / "verified-trees.txt")})


def test_the_unit_pool_deals_files_out_by_their_committed_durations_and_runs_the_domain_apart(tmp_path, pool_checkout):
    root, environment = pool_checkout

    done = pool_run(tmp_path, root, environment)

    assert done.returncode == 0, done.stdout + done.stderr
    runs = sorted(sorted(json.loads(line)) for line in (tmp_path / "runs").read_text().splitlines())
    assert runs == [["tests/domain/test_rules.py"], ["tests/test_b.py", "tests/test_c.py", "tests/test_d.py"],
                    ["tests/test_heavy.py", "tests/test_new.py"]], (
        "each process gets 30 s of the committed durations, the heaviest file first; a file the durations do not "
        "name weighs their median, 10 s")


def test_a_file_the_durations_do_not_name_is_dealt_as_their_median(tmp_path, pool_checkout):
    root, environment = pool_checkout
    (root / "platform/tests/durations.json").write_text(json.dumps(
        {"tests/test_heavy.py": 30, "tests/test_b.py": 10, "tests/test_c.py": 10, "tests/test_d.py": 8,
         "tests/test_gone.py": 99}))
    git_in(root, "commit", "-qam", "a lighter test_d")

    done = pool_run(tmp_path, root, environment)

    assert done.returncode == 0, done.stdout + done.stderr
    runs = sorted(sorted(json.loads(line)) for line in (tmp_path / "runs").read_text().splitlines())
    assert runs == [["tests/domain/test_rules.py"], ["tests/test_b.py", "tests/test_c.py", "tests/test_new.py"],
                    ["tests/test_d.py", "tests/test_heavy.py"]], (
        "test_new.py weighs the median of 30, 10, 10, 8 and 99, 10 s, so it is dealt before test_d.py's 8 s and "
        "fills the second process to 30 s; weighed 0, 1, the mean or the largest, it lands elsewhere")


def test_a_failing_shard_fails_the_run_and_prints_its_pytest_lines_beside_the_green_ones(tmp_path, pool_checkout):
    root, environment = pool_checkout

    done = pool_run(tmp_path, root, {**environment, "POOL_FAILING": "tests/test_c.py"})

    assert done.returncode == 1, done.stdout + done.stderr
    assert "FAILED tests/test_c.py::test_one - assert 0" in done.stdout
    assert "2 passed in 0.01s" in done.stdout and "1 passed in 0.01s" in done.stdout


def test_a_run_asked_to_record_its_durations_writes_seconds_per_test_file(tmp_path, pool_checkout):
    root, environment = pool_checkout
    recorded = tmp_path / "durations.json"
    recorded.write_text(json.dumps({"tests/test_b.py": 7, "tests/test_gone.py": 99}))

    done = pool_run(tmp_path, root, {**environment, "CR_UNIT_DURATIONS": str(recorded)})

    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(recorded.read_text()) == {name: 1.5 for name in POOL_FILES}, (
        "each file gets the seconds its test cases took, and a file no longer in the tree is dropped")


def test_a_run_of_some_files_records_their_seconds_and_keeps_the_entries_of_the_files_it_did_not_run(
        tmp_path, pool_checkout):
    root, environment = pool_checkout
    recorded = tmp_path / "durations.json"
    recorded.write_text(json.dumps({"tests/test_b.py": 7, "tests/test_c.py": 4, "tests/test_gone.py": 99}))
    plan = "unit some\nunit-file tests/test_b.py\nunit-file tests/test_new.py\nacceptance none\nfront no\n"

    done = pool_run(tmp_path, root, {**environment, "POOL_PLAN": plan, "CR_UNIT_DURATIONS": str(recorded)})

    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(recorded.read_text()) == {
        "tests/test_b.py": 1.5, "tests/test_c.py": 4, "tests/test_new.py": 1.5,
    }, "test_c.py did not run, so its 4 s stays; test_gone.py is no longer in the tree"


def test_the_committed_durations_give_seconds_for_test_files_under_platform_tests():
    durations = json.loads((ROOT / "platform/tests/durations.json").read_text())

    assert durations and all(name.startswith("tests/") and name.endswith(".py") for name in durations)
    assert all(isinstance(seconds, (int, float)) and seconds >= 0 for seconds in durations.values())


@pytest.mark.parametrize("front", [
    ("front-related front/src/strings.test.ts\nfront-related front/src/wargame.ts\nfront yes\n",
     "vitest related --run --passWithNoTests src/strings.test.ts src/wargame.ts"),
    ("front yes\n", "vitest run"),
])
def test_a_plan_naming_front_files_runs_vitest_related_to_them_and_any_other_front_change_every_test(
        tmp_path, pool_checkout, front):
    root, environment = pool_checkout
    plan, expected = front
    asked = tmp_path / "npx-calls"
    executable(tmp_path / "tools/npx", f'echo "$*" >> "{asked}"\necho "      Tests  3 passed (3)"\n')

    done = pool_run(tmp_path, root, {**environment, "POOL_PLAN": f"unit none\nacceptance none\n{plan}"})

    assert done.returncode == 0 and "front/ vitest" in done.stdout and "FAIL" not in done.stdout, done.stdout
    assert asked.read_text().splitlines() == [expected], (
        "bin/verify --changed hands vitest related the files bin/select-tests names, and runs every test otherwise")
