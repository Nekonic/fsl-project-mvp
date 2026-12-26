import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "openapi: 3.0.3\ninfo:\n  title: exported\n"
READ_DOCUMENTS = ["tests/seams/test_isolation_seams.py", "tests/seams/test_reader_documents.py", "tests/seams/test_replaced_forms.py",
                  "tests/training/round/test_second_processes.py"]
UNIT_FILES = ["tests/domain/test_rules.py", "tests/test_b.py", *READ_DOCUMENTS]

PYTHON = f"""#!{sys.executable}
import os
import sys
from pathlib import Path

argv = sys.argv[1:]
if argv[0] == "-":
    os.execv("{sys.executable}", ["{sys.executable}", *argv])
with open(os.environ["CALLS"], "a") as calls:
    calls.write(" ".join(["python", *argv]) + "\\n")
if "--file" in argv:
    Path(argv[argv.index("--file") + 1]).write_text({SCHEMA!r})
sys.exit(any(failing in argv for failing in os.environ["FAILING"].split()))
"""
TOOL = """#!/bin/sh
echo "{name} $*" >> "$CALLS"
case " $FAILING " in *" {name} "*) exit 1 ;; esac
"""


class Checkout:
    def __init__(self, home):
        self.home, self.root, self.tools = home, home / "checkout", home / "tools"
        self.calls, self.trees = home / "calls", home / "verified-trees.txt"
        for path, text in {"openapi/schema.yaml": SCHEMA, "docs/STATE.md": "", "bots/prompts/defender.md": "",
                           ".gitignore": ".venv\nnode_modules\n",
                           "bin/verify": (ROOT / "bin/verify").read_text(), ".venv/bin/python": PYTHON,
                           **{f"platform/{name}": "" for name in UNIT_FILES}}.items():
            self.write(path, text)
        (self.root / "front/node_modules").mkdir(parents=True)
        self.tools.mkdir()
        for name in ("npm", "npx"):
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

    def verify(self, *arguments, failing=""):
        self.calls.write_text("")
        kept = {name: value for name, value in os.environ.items() if not name.startswith("CR_")}
        done = subprocess.run(
            [str(self.root / "bin/verify"), *arguments], capture_output=True, text=True, timeout=60, cwd=self.root,
            env={**kept, "PATH": f"{self.tools}:/usr/bin:/bin", "TMPDIR": str(self.home), "CR_UNIT_JOBS": "2",
                 "CR_VERIFIED_TREES": str(self.trees), "CALLS": str(self.calls), "FAILING": failing})
        return done.returncode, self.calls.read_text().splitlines(), done.stdout + done.stderr


def processes(calls):
    return [[word for word in call.split() if word.startswith("tests/")] for call in calls if " pytest " in call]


@pytest.fixture
def checkout(tmp_path):
    return Checkout(tmp_path)


def test_a_run_with_no_virtual_environment_or_with_an_argument_checks_nothing_and_fails(checkout):
    assert checkout.verify("--changed")[:2] == (2, [])

    (checkout.root / ".venv/bin/python").unlink()
    code, calls, said = checkout.verify()
    assert (code, calls) == (1, []) and "No .venv" in said


def test_every_test_file_runs_once_the_domain_apart_and_one_failing_process_fails_the_run(checkout):
    code, calls, said = checkout.verify()

    assert code == 0, said
    assert Counter(name for names in processes(calls) for name in names) == Counter(UNIT_FILES)
    assert ["tests/domain/test_rules.py"] in processes(calls) and len(processes(calls)) == 3
    assert "npx vitest run" in calls
    for failing in (*UNIT_FILES, "npm", "npx"):
        code, _, said = checkout.verify(failing=failing)
        assert code == 1 and "FAIL" in said, failing


@pytest.mark.parametrize("written,removed,committed,whole", [
    ({"docs/STATE.md": "changed"}, None, True, False),
    ({"docs/new.md": "", "README.md": ""}, None, False, False),
    ({"docs/STATE.md": "changed", "platform/tests/test_b.py": "changed"}, None, True, True),
    ({"docs/STATE.md": "changed", "platform/untracked.py": ""}, None, False, True),
    ({"docs/moved.md": "the code"}, "platform/code.py", True, True),
    ({"bots/prompts/defender.md": "changed"}, None, True, True),
])
def test_a_change_to_documents_alone_runs_only_the_tests_that_read_them(checkout, written, removed, committed, whole):
    checkout.write("platform/code.py", "the code")
    checkout.commit()
    checkout.git("update-ref", "refs/remotes/origin/dev", "HEAD")
    for path, text in written.items():
        checkout.write(path, text)
    if removed:
        (checkout.root / removed).unlink()
    if committed:
        checkout.commit()

    code, calls, said = checkout.verify()

    assert code == 0, said
    assert sorted(name for names in processes(calls) for name in names) == sorted(UNIT_FILES if whole else READ_DOCUMENTS)
    assert ("npx vitest run" in calls) is whole
    assert checkout.verify(failing=READ_DOCUMENTS[0])[0] == 1


def test_a_committed_schema_the_code_no_longer_exports_fails_the_run_and_the_export_is_left_to_commit(checkout):
    checkout.write("openapi/schema.yaml", SCHEMA.replace("exported", "stale"))
    checkout.commit()

    code, _, said = checkout.verify()

    assert code == 1 and "openapi/schema.yaml was stale" in said
    assert (checkout.root / "openapi/schema.yaml").read_text() == SCHEMA


def test_a_tree_is_recorded_only_when_it_passed_with_nothing_uncommitted(checkout):
    base = checkout.git("rev-parse", "origin/dev")
    checkout.write("platform/tests/test_b.py", "changed")
    checkout.commit()
    tree = checkout.git("rev-parse", "HEAD^{tree}")

    assert checkout.verify(failing="tests/test_b.py")[0] == 1
    checkout.write("platform/tests/test_untracked.py", "")
    assert checkout.verify()[0] == 0
    assert not checkout.trees.exists()

    (checkout.root / "platform/tests/test_untracked.py").unlink()
    assert checkout.verify()[0] == 0
    assert checkout.trees.read_text().splitlines() == [f"{base} {tree}"]
