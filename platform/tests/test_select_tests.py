import importlib.util
import os
import re
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
loader = SourceFileLoader("select_tests", str(ROOT / "bin/select-tests"))
selector = importlib.util.module_from_spec(importlib.util.spec_from_loader("select_tests", loader))
sys.modules["select_tests"] = selector
loader.exec_module(selector)

HERE = "from pathlib import Path\n\nROOT = Path(__file__).resolve().parents[2]\n"
FILES = {
    "docs/STATE.md": "state\n",
    "platform/pytest.ini": "[pytest]\n",
    "platform/topology.py": "def layout():\n    return []\n",
    "platform/scoreboard.py": "def standings():\n    return {}\n",
    "platform/orphan.py": "VALUE = 1\n",
    "platform/match/__init__.py": "",
    "platform/match/views.py": "import topology\n\n\ndef show(request):\n    return topology.layout()\n",
    "platform/cr/__init__.py": "",
    "platform/cr/urls.py": "from django.urls import path\n\nfrom match import views\nfrom training import views as content\n\n"
                           'urlpatterns = [path("api/show/", views.show), path("api/wargames/<str:name>/", content.wargame)]\n',
    "platform/training/__init__.py": "",
    "platform/training/models.py": "",
    "platform/training/migrations/__init__.py": "",
    "platform/training/migrations/0001_initial.py": "",
    "platform/training/views.py": "def wargame(request, name):\n    return open(f'wargames/{name}/wargame.json')\n",
    "platform/sandbox/__init__.py": "",
    "platform/sandbox/cloud_config.py": "",
    "wargames/w1/wargame.json": "{}\n",
    "front/src/Score.tsx": "",
    "deploy/nginx/extra.conf": "server {}\n",
    "deploy/suricata/local.rules": "alert\n",
    "bin/show-state": "#!/bin/sh\ncat docs/STATE.md\n",
    "bin/cloud": "#!/usr/bin/env python3\n" + HERE + 'REBUILD = ROOT / "bin/rebuild"\n'
                 'SourceFileLoader("rebuild", str(REBUILD))\n',
    "bin/rebuild": "#!/usr/bin/env python3\n" + HERE + 'spec_from_file_location("c", ROOT / "platform/sandbox/cloud_config.py")\n',
    "test/conftest.py": 'pytest_plugins = ["shared_rounds"]\n',
    "test/shared_rounds.py": "",
    "test/test_rules.py": "RULES = 'deploy/suricata/local.rules'\n",
    "test/test_sample.py": "",
    "platform/tests/__init__.py": "",
    "platform/tests/conftest.py": "",
    "platform/tests/test_import.py": "import topology\n",
    "platform/tests/test_import_of_an_import.py": "from match import views\n",
    "platform/tests/test_request.py": "def test_it(client):\n    client.get('/api/show/?all=1')\n",
    "platform/tests/test_request_with_a_name.py": "def test_it(client):\n    client.get(f\"/api/wargames/{'w1'}/\")\n",
    "platform/tests/test_name.py": "NAMED = ('Score.tsx', 'local.rules', 'match/views.py')\n",
    "platform/tests/test_glob.py": HERE + 'FOUND = (ROOT / "deploy").rglob("*.conf")\n',
    "platform/tests/test_load.py": HERE + 'SourceFileLoader("cloud", str(ROOT / "bin/cloud"))\n',
    "platform/tests/test_script.py": "SCRIPT = '''\nopen('docs/STATE.md')\n'''\n\nrun([python, '-c', SCRIPT])\n",
    "platform/tests/test_built_script.py": HERE + "SCRIPT = f'''\nexec(open('{ROOT}/platform/scoreboard.py').read())\n'''\n",
    "platform/tests/test_shell.py": "SHOWN = 'cd \"$1\"\\nbin/show-state\\n'\n\n\ndef shell(script):\n"
                                    "    run(['sh', '-c', script])\n\n\ndef test_it():\n    shell(SHOWN)\n",
    "platform/tests/test_data.py": "WAS = 'new'\nSAID = f'''| doc | said |\n| docs/STATE.md | {WAS} |\n'''\n"
                                   "PLAIN = '''| doc |\n| docs/STATE.md |\n'''\n",
    "platform/tests/test_migrations_complete.py": "",
    "platform/tests/test_store_postgres.py": "",
    "platform/tests/users/test_first_account.py": "",
    "platform/tests/seams/test_replaced_forms.py": "",
}
MIGRATING = {"migrations_complete", "store_postgres", "first_account"}


def git(root, *arguments):
    return subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *arguments], cwd=root,
                          check=True, capture_output=True, text=True).stdout.strip()


def write(root, files):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


def small_repository(root):
    write(root, FILES)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")
    return root


@pytest.fixture(scope="module")
def repository(tmp_path_factory):
    return small_repository(tmp_path_factory.mktemp("repository"))


def planned(root, **changed):
    plan = selector.plan_lines(selector.select(root, changed))

    def named(kind, item):
        said = next(line.split(" ", 1)[1] for line in plan if line.startswith(f"{kind} "))
        return {Path(line.split(" ", 1)[1]).stem.removeprefix("test_") for line in plan
                if line.startswith(f"{item} ")} if said == "some" else said

    return named("unit", "unit-file"), named("acceptance", "acceptance-module"), [
        line for line in plan if line.startswith("front")]


@pytest.mark.parametrize("change,unit,acceptance", [
    ("platform/topology.py", {"import", "import_of_an_import", "request"}, "full"),
    ("platform/match/views.py", {"import_of_an_import", "request", "name"}, "full"),
    ("platform/scoreboard.py", {"built_script"}, "full"),
    ("platform/sandbox/cloud_config.py", {"load"}, "full"),
    ("platform/training/models.py", MIGRATING, "full"),
    ("wargames/w1/wargame.json", {"request_with_a_name"}, "full"),
    ("front/src/Score.tsx", {"name"}, "none"),
    ("bin/rebuild", {"load"}, "none"),
    ("bin/show-state", {"shell"}, "none"),
    ("deploy/nginx/extra.conf", {"glob"}, "full"),
    ("deploy/suricata/local.rules", {"name"}, {"rules"}),
    ("docs/STATE.md", {"script", "shell"}, "none"),
    ("test/shared_rounds.py", set(), {"rules", "sample"}),
    ("test/test_sample.py", set(), {"sample"}),
    ("platform/tests/test_data.py", {"data"}, "none"),
    ("platform/orphan.py", "full", "full"),
    ("platform/training/migrations/0001_initial.py", "full", "full"),
    ("platform/tests/conftest.py", "full", "none"),
    ("platform/pytest.ini", "full", "none"),
])
def test_a_change_runs_every_test_that_reaches_it_and_all_of_them_when_none_is_known_to(
        repository, change, unit, acceptance):
    ran_always = {"replaced_forms"}

    assert planned(repository, **{change: "M"})[:2] == (unit if unit == "full" else unit | ran_always, acceptance)


def test_a_deleted_module_runs_the_tests_still_importing_it(tmp_path):
    root = small_repository(tmp_path)
    (root / "platform/topology.py").unlink()

    assert planned(root, **{"platform/topology.py": "D"})[0] >= {"import", "import_of_an_import"}


def test_the_change_is_what_was_committed_since_origin_dev_and_what_is_not_committed_yet(tmp_path):
    root = small_repository(tmp_path)
    git(root, "branch", "-M", "dev")
    git(root, "update-ref", "refs/remotes/origin/dev", "HEAD")
    write(root, {"platform/topology.py": "changed\n"})
    (root / "platform/orphan.py").unlink()
    git(root, "commit", "-qam", "change")
    write(root, {"platform/scoreboard.py": "changed\n", "platform/new.py": ""})

    base = selector.default_base(root)

    committed = {"platform/topology.py": "M", "platform/orphan.py": "D"}
    assert selector.changed_files(root, f"{base}..HEAD") == committed
    assert selector.changed_files(root, base) == {**committed, "platform/scoreboard.py": "M", "platform/new.py": "A"}


@pytest.mark.parametrize("changed,front", [
    ({"front/src/Score.tsx": "M", "front/src/score.test.tsx": "A"}, "related"),
    ({"front/src/Score.tsx": "D"}, "whole"),
    ({"front/src/Score.tsx": "M", "front/src/theme/tokens.css": "M"}, "whole"),
    ({"front/src/testing/setup.ts": "M"}, "whole"),
    ({"front/src/api/schema.d.ts": "M"}, "whole"),
    ({"front/vite.config.ts": "M"}, "whole"),
    ({"strings/console.json": "M"}, "whole"),
    ({"openapi/schema.yaml": "M"}, "whole"),
    ({"wargames/w1/wargame.json": "M"}, "whole"),
    ({"platform/cr/config.py": "M"}, "whole"),
    ({"platform/topology.py": "M"}, "none"),
])
def test_a_front_change_runs_every_front_test_unless_imports_show_the_ones_it_reaches(repository, changed, front):
    related = [f"front-related {path}" for path in sorted({*changed, *selector.FRONT_READS_SOURCE})]

    assert planned(repository, **changed)[2] == {
        "related": [*related, "front yes"], "whole": ["front yes"], "none": ["front no"]}[front]


READS = re.compile(r"\b(readFileSync|readdirSync|existsSync|statSync)\(\s*(?:[\"`]([^\"`\\]*)[\"`]\s*[,)])?")
IMPORTS = re.compile(r"""^import\b[^;]*?["'](\.{1,2}/[^"'?]+)["'];""", re.M)


def reads_more_than_it_imports(test):
    text = test.read_text()
    imported = {os.path.normpath(test.parent / f"{named}{suffix}") for named in IMPORTS.findall(text)
                for suffix in ("", ".ts", ".tsx", "/index.ts", "/index.tsx")}
    for call, literal in READS.findall(text):
        pattern = os.path.normpath("front/" + re.sub(r"\$\{[^}]*\}", "*", literal)) + "/*" * (call == "readdirSync")
        found = [path for path in ROOT.glob(pattern) if path.is_file()] if literal else []
        names = [str(path.relative_to(ROOT)) for path in found if str(path) not in imported]
        if not found or any(selector.FRONT_IMPORTED.fullmatch(name) or not selector.reaches_front(name) for name in names):
            return True
    return "import.meta.glob" in text or "?raw" in text


def test_a_front_test_that_reads_a_source_it_does_not_import_runs_with_every_related_run():
    tests = [test for test in (ROOT / "front/src").rglob("*.test.ts*") if reads_more_than_it_imports(test)]

    assert tests and {str(test.relative_to(ROOT)) for test in tests} <= set(selector.FRONT_READS_SOURCE)


def test_a_test_that_lists_the_tracked_files_runs_on_every_change():
    listing = {str(path.relative_to(ROOT)) for path in (ROOT / "platform/tests").rglob("test_*.py")
               if re.search(r'"git", "ls' r'-files"', path.read_text(encoding="utf-8"))}

    assert listing and listing <= set(selector.EVERY_FILE_READERS)
