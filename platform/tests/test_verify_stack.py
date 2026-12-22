import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "openapi: 3.0.3\ninfo:\n  title: exported\n"
UNIT_FILES = ["tests/domain/test_rules.py", "tests/seams/test_a.py", "tests/test_b.py", "tests/test_c.py"]
NOTHING = "unit none\nacceptance none\nfront no\n"
UNIT = "unit some\n" + "".join(f"unit-file {name}\n" for name in UNIT_FILES[:3]) + "acceptance none\nfront no\n"
LIVE = "unit none\nacceptance some\nacceptance-module test_pvp\nfront no\n"

PYTHON = f"""#!{sys.executable}
import os
import sys
from pathlib import Path

argv = sys.argv[1:]
if argv[0] == "-":
    os.execv("{sys.executable}", ["{sys.executable}", *argv])
with open(os.environ["CALLS"], "a") as calls:
    calls.write(" ".join(["python", *argv]) + "\\n")
if "--plan" in argv:
    Path(argv[argv.index("--plan") + 1]).write_text(os.environ["SELECTED"])
if "--file" in argv:
    Path(argv[argv.index("--file") + 1]).write_text({SCHEMA!r})
sys.exit(any(failing in argv for failing in os.environ["FAILING"].split()))
"""
TOOL = """#!/bin/sh
echo "{name} $*" >> "$CALLS"
case "{name} $1" in "docker inspect") echo "$STACK_OF" ;; esac
case " $FAILING " in *" {name} "*) exit 1 ;; esac
"""
PLAYS = """import os
from types import SimpleNamespace

LISTENERS = []


def play(wargame):
    if "play" in os.environ["FAILING"]:
        raise RuntimeError("no slot came free")
    return SimpleNamespace(allocation=5)


def sensor_runs_the_declared_rules(played):
    return "ok"


def close(played):
    return SimpleNamespace(ok=True, text="")
"""
BOTS = {
    "bots/__init__.py": "",
    "bots/signin.py": "def signed_in(url, timeout):\n    return url\n",
    "bots/rest.py": "import os\nfrom types import SimpleNamespace\n\n\ndef request(session, operation, **named):\n"
                    "    return SimpleNamespace(status_code=200, content=os.environ['OPEN_ROUNDS'])\n",
}


class Checkout:
    def __init__(self, home):
        self.home, self.root, self.tools = home, home / "checkout", home / "tools"
        self.calls, self.trees = home / "calls", home / "verified-trees.txt"
        for path, text in {"openapi/schema.yaml": SCHEMA, "front/src/App.tsx": "", "test/plays.py": PLAYS, **BOTS,
                           ".gitignore": ".venv\nnode_modules\n__pycache__\n",
                           "bin/verify": (ROOT / "bin/verify").read_text(), ".venv/bin/python": PYTHON,
                           **{f"platform/{name}": "" for name in UNIT_FILES}}.items():
            self.write(path, text)
        (self.root / "front/node_modules").mkdir()
        self.tools.mkdir()
        for name in ("docker", "curl", "npm", "npx"):
            (self.tools / name).write_text(TOOL.format(name=name))
        for path in (*self.tools.iterdir(), self.root / "bin/verify", self.root / ".venv/bin/python"):
            path.chmod(0o755)
        self.git("init", "-q")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/dev", "HEAD")

    def write(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text)

    def git(self, *arguments):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments], cwd=self.root,
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "x")

    def verify(self, *arguments, plan=NOTHING, failing="", **said):
        self.calls.write_text("")
        kept = {name: value for name, value in os.environ.items() if not name.startswith("CR_")}
        done = subprocess.run(
            [str(self.root / "bin/verify"), "--changed", *arguments], capture_output=True, text=True, timeout=60,
            cwd=self.root, env={**kept, "PATH": f"{self.tools}:/usr/bin:/bin", "TMPDIR": str(self.home), "SELECTED": plan,
                                "CR_UNIT_JOBS": "2", "CR_VERIFIED_TREES": str(self.trees), "CALLS": str(self.calls), "FAILING": failing,
                                "STACK_OF": str(self.root), "OPEN_ROUNDS": "[]", **said})
        return done.returncode, self.calls.read_text().splitlines(), done.stdout + done.stderr


@pytest.fixture
def checkout(tmp_path):
    return Checkout(tmp_path)


def test_a_run_that_cannot_choose_its_tests_fails(checkout):
    code, calls, said = checkout.verify(failing="bin/select-tests")
    assert code == 1 and len(calls) == 1, said

    (checkout.root / ".venv/bin/python").unlink()
    code, calls, said = checkout.verify()
    assert (code, calls) == (1, []) and "No .venv" in said


@pytest.mark.parametrize("plan,ran", [(UNIT, UNIT_FILES[:3]), (UNIT.replace("unit some", "unit all"), UNIT_FILES)])
def test_every_test_file_of_the_plan_runs_once_the_domain_apart_and_one_failing_process_fails_the_run(
        checkout, plan, ran):
    code, calls, said = checkout.verify(plan=plan)
    processes = [[word for word in call.split() if word.startswith("tests/")] for call in calls if " pytest " in call]

    assert code == 0, said
    assert Counter(name for names in processes for name in names) == Counter(ran)
    assert ["tests/domain/test_rules.py"] in processes and len(processes) == 3
    for name in ran:
        code, _, said = checkout.verify(plan=plan, failing=name)
        assert code == 1 and "FAIL" in said, name


def test_a_committed_schema_the_code_no_longer_exports_fails_the_run_and_the_export_is_left_to_commit(checkout):
    checkout.write("openapi/schema.yaml", SCHEMA.replace("exported", "stale"))
    checkout.commit()

    code, _, said = checkout.verify(plan=UNIT)

    assert code == 1 and "openapi/schema.yaml was stale" in said
    assert (checkout.root / "openapi/schema.yaml").read_text() == SCHEMA


RELATED = "front-related front/src/strings.test.ts\nfront-related front/src/wargame.ts\nfront yes\n"


@pytest.mark.parametrize("plan,uncommitted,arguments,asked", [
    ("front no\n", "", [], []),
    ("front yes\n", "", [], ["npx vitest run"]),
    (RELATED, "", [], ["npx vitest related --run --passWithNoTests src/strings.test.ts src/wargame.ts"]),
    ("front no\n", "front/src/App.tsx", [], ["npx vitest run"]),
    ("front no\n", "strings/console.json", [], ["npx vitest run"]),
    ("front no\n", "", ["origin/dev~1"], ["npx vitest run"]),
])
def test_a_front_change_planned_uncommitted_or_since_the_base_runs_the_front_checks(
        checkout, plan, uncommitted, arguments, asked):
    checkout.write("front/src/App.tsx", "changed")
    checkout.commit()
    checkout.git("update-ref", "refs/remotes/origin/dev", "HEAD")
    if uncommitted:
        checkout.write(uncommitted, "changed again")
    plan = f"unit none\nacceptance none\n{plan}"

    code, calls, said = checkout.verify(*arguments, plan=plan)

    assert code == 0 and [call for call in calls if call.startswith("npx")] == asked, said
    for tool in ("npm", "npx") if asked else ():
        assert checkout.verify(*arguments, plan=plan, failing=tool)[0] == 1, tool


def test_a_tree_is_recorded_only_when_it_passed_whole_against_origin_dev(checkout):
    base = checkout.git("rev-parse", "origin/dev")
    checkout.write("platform/tests/test_b.py", "changed")
    checkout.commit()
    tree = checkout.git("rev-parse", "HEAD^{tree}")

    assert checkout.verify("HEAD", plan=UNIT)[0] == 0
    assert checkout.verify(plan=UNIT, failing="tests/test_b.py")[0] == 1
    checkout.write("platform/tests/test_untracked.py", "")
    assert checkout.verify(plan=UNIT)[0] == 0
    assert not checkout.trees.exists()

    (checkout.root / "platform/tests/test_untracked.py").unlink()
    assert checkout.verify(plan=UNIT)[0] == 0
    assert checkout.trees.read_text().splitlines() == [f"{base} {tree}"]


@pytest.mark.parametrize("said,restarted,played,code", [
    ({}, True, True, 0),
    ({"failing": "bin/acceptance"}, True, True, 1),
    ({"failing": "play"}, True, False, 1),
    ({"failing": "curl"}, True, False, 1),
    ({"STACK_OF": "/"}, False, False, 1),
    ({"STACK_OF": ""}, False, False, 1),
    ({"OPEN_ROUNDS": '[{"round": 41}]'}, False, False, 1),
])
def test_acceptance_restarts_this_checkout_s_idle_stack_alone_and_plays_once_a_round_started(
        checkout, said, restarted, played, code):
    if said.get("failing") == "curl":
        (checkout.tools / "sleep").write_text("#!/bin/sh\n")
        (checkout.tools / "sleep").chmod(0o755)

    exited, calls, output = checkout.verify("--live", plan=LIVE, **said)

    assert exited == code, output
    assert ("docker compose restart platform" in calls) is restarted
    assert ("python bin/acceptance --only test_pvp" in calls) is played
