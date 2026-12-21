import importlib.util
import os
import re
import shutil
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_selector():
    loader = SourceFileLoader("select_tests", str(ROOT / "bin/select-tests"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("select_tests", loader))
    sys.modules["select_tests"] = module
    loader.exec_module(module)
    return module


selector = load_selector()


def git(root, *argv):
    return subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *argv],
        cwd=root, check=True, capture_output=True,
    ).stdout


def write(root, files):
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")

    def build(files):
        write(root, files)
        git(root, "add", "-A")
        git(root, "commit", "-qm", "start")
        return root

    return build


SMALL = {
    "README.md": "# range\n",
    "docs/STATE.md": "state\n",
    "platform/topology.py": "def layout():\n    return []\n",
    "platform/scoreboard.py": "def standings():\n    return {}\n",
    "platform/match/__init__.py": "",
    "platform/match/views.py": "import topology\n\ndef show():\n    return topology.layout()\n",
    "platform/tests/__init__.py": "",
    "platform/tests/test_topology.py": "import topology\n\ndef test_layout():\n    assert topology.layout() == []\n",
    "platform/tests/test_views.py": "from match import views\n\ndef test_show():\n    assert views.show() == []\n",
    "platform/tests/test_scoreboard.py": "import scoreboard\n\ndef test_standings():\n    assert scoreboard.standings() == {}\n",
    "front/src/panes/Score.tsx": "export function Score() { return null }\n",
    "platform/tests/test_score_pane.py": (
        "from pathlib import Path\n\nPANE = 'Score.tsx'\n\n"
        "def test_pane_is_named():\n    assert PANE\n"
    ),
}


def selected(chosen):
    return sorted(path.rsplit("/", 1)[-1] for path in chosen.unit)


def test_a_docs_only_change_selects_no_test(repo):
    root = repo(SMALL)

    chosen = selector.select(root, {"README.md": "M", "docs/STATE.md": "M"})

    assert chosen.docs_only
    assert selector.plan_lines(chosen) == ["unit none", "acceptance none", "front no"]


def test_a_module_change_selects_the_test_files_that_import_it(repo):
    root = repo(SMALL)

    chosen = selector.select(root, {"platform/topology.py": "M"})

    assert selected(chosen) == ["test_topology.py", "test_views.py"], (
        "test_topology imports topology and test_views imports match.views, which imports "
        "it; test_scoreboard reaches neither"
    )
    assert chosen.unit_kind == "some"


def test_a_front_change_selects_the_tests_naming_that_file(repo):
    root = repo(SMALL)

    chosen = selector.select(root, {"front/src/panes/Score.tsx": "M"})

    assert selected(chosen) == ["test_score_pane.py"]
    assert chosen.acceptance_kind == "none", "the front end is not range-facing"


def test_a_front_change_committed_on_dev_itself_is_seen_against_origin_dev(repo):
    root = repo(SMALL)
    git(root, "branch", "-M", "dev")
    git(root, "update-ref", "refs/remotes/origin/dev", "HEAD")
    write(root, {"front/src/panes/Score.tsx": "export function Score() { return 2 }\n"})
    git(root, "commit", "-qam", "front on dev")

    base = selector.default_base(root)
    chosen = selector.select(root, selector.changed_files(root, base))

    assert base == git(root, "rev-parse", "origin/dev").decode().strip(), (
        "committed on the local dev branch, merge-base with dev is HEAD itself and hides the change"
    )
    assert selector.plan_lines(chosen)[-1] == "front yes"


def test_a_committed_front_change_since_the_default_base_tells_bin_verify_to_run_the_front_tests(repo):
    root = repo(SMALL)
    git(root, "branch", "dev")
    write(root, {"front/src/panes/Score.tsx": "export function Score() { return 1 }\n"})
    git(root, "commit", "-qam", "front")

    chosen = selector.select(root, selector.changed_files(root, selector.default_base(root)))

    assert chosen.changed == {"front/src/panes/Score.tsx": "M"}
    assert selector.plan_lines(chosen)[-1] == "front yes"
    assert selector.plan_lines(selector.select(root, {"platform/topology.py": "M"}))[-1] == "front no"
    assert 'grep -qx "front yes" "$PLAN"' in (ROOT / "bin/verify").read_text()


def front_plan(root, changed):
    return [line for line in selector.plan_lines(selector.select(root, changed)) if line.startswith("front")]


def test_a_change_to_front_sources_alone_runs_vitest_related_and_any_other_front_change_the_whole_run(repo):
    root = repo(SMALL)

    changed = {"front/src/panes/Score.tsx": "M", "front/src/panes/score.test.tsx": "A"}
    assert front_plan(root, changed) == [
        f"front-related {path}" for path in sorted({*changed, *selector.FRONT_READS_SOURCE})] + ["front yes"], (
        "vitest related runs the tests importing the changed files and the tests that read the sources as text")
    for whole in ({"front/src/panes/Score.tsx": "D"}, {"front/src/testing/setup.ts": "M"},
                  {"front/src/testing/fakeEventSource.ts": "M"}, {"front/src/theme/tokens.css": "M"}, {"front/src/panes/map-symbols/kali.svg": "M"},
                  {"front/package-lock.json": "M"}, {"front/vite.config.ts": "M"}, {"front/mock/fixtures/home.ts": "M"},
                  {"front/src/api/schema.d.ts": "M"}, {"strings/console.json": "M"}, {"openapi/schema.yaml": "M"},
                  {"front/src/panes/Score.tsx": "M", "front/src/theme/tokens.css": "M"}):
        assert front_plan(root, whole) == ["front yes"], (
            f"vitest related follows imports only, so {whole} needs every front test")
    assert front_plan(root, {"platform/topology.py": "M"}) == ["front no"]


def test_a_file_outside_front_that_a_front_test_reads_runs_the_front_tests(repo):
    root = repo(SMALL)

    for read in ("wargames/w1/wargame.json", "wargames/w2/wargame.json", "platform/cr/config.py"):
        assert front_plan(root, {read: "M"}) == ["front yes"], read
    assert front_plan(root, {"wargames/w1/target/app.py": "M"}) == ["front no"]


def test_every_front_test_that_reads_files_reads_the_sources_as_text_or_only_what_it_imports_or_sends_to_the_whole_run():
    reading = re.compile(r"readFileSync|readdirSync|existsSync|statSync|import\.meta\.glob")
    readers = sorted(str(test.relative_to(ROOT)) for test in (ROOT / "front/src").rglob("*.test.ts*")
                     if reading.search(test.read_text()))

    assert sorted(selector.FRONT_READS_SOURCE + selector.FRONT_READS_IMPORTS_OR_DATA) == readers, (
        "vitest related follows imports only: a front test that reads files is listed in FRONT_READS_SOURCE when it "
        "reads a .ts or .tsx file it does not import, so it runs on every related run, or in "
        "FRONT_READS_IMPORTS_OR_DATA when it reads only what it imports or a file that sends a change to the whole run")
    assert not set(selector.FRONT_READS_SOURCE) & set(selector.FRONT_READS_IMPORTS_OR_DATA)


FRONT_FILE_READ = re.compile(r"\b(readFileSync|readdirSync|existsSync|statSync)\(")
LITERAL_PATH = re.compile(r"""\s*(?:"([^"\\]*)"|`([^`\\]*)`)\s*[,)]""")
TEMPLATE_HOLE = re.compile(r"\$\{[^}]*\}")
RELATIVE_IMPORT = re.compile(r"""^import\b[^;]*?["'](\.{1,2}/[^"'?]+)["'];""", re.M)


def imported_by(test, text):
    found = set()
    for spec in RELATIVE_IMPORT.findall(text):
        base = os.path.normpath(test.parent / spec)
        found.update(str(Path(base + suffix).relative_to(ROOT)) for suffix in ("", ".ts", ".tsx", "/index.ts", "/index.tsx")
                     if Path(base + suffix).is_file())
    return found


def files_read_by(text):
    if "import.meta.glob" in text or "?raw" in text:
        return None
    read = []
    for call in FRONT_FILE_READ.finditer(text):
        literal = LITERAL_PATH.match(text, call.end())
        if literal is None:
            return None
        pattern = os.path.normpath("front/" + TEMPLATE_HOLE.sub("*", literal.group(1) or literal.group(2) or ""))
        if call.group(1) == "readdirSync":
            pattern += "/*"
        matched = [str(path.relative_to(ROOT)) for path in ROOT.glob(pattern) if path.is_file()]
        if not matched:
            return None
        read += matched
    return read


def reads_the_sources(test, text):
    read = files_read_by(text)
    if read is None:
        return True
    imported = imported_by(test, text)
    return any(path not in imported and (selector.FRONT_IMPORTED.fullmatch(path) or not selector.reaches_front(path))
               for path in read)


def test_a_front_test_is_listed_as_reading_the_sources_unless_every_file_it_reads_is_one_it_imports_or_one_that_runs_every_front_test():
    listed = [ROOT / path for path in selector.FRONT_READS_SOURCE + selector.FRONT_READS_IMPORTS_OR_DATA]

    assert sorted(str(test.relative_to(ROOT)) for test in listed if reads_the_sources(test, test.read_text())) == sorted(
        selector.FRONT_READS_SOURCE), (
        "vitest related runs a test only when the change reaches what it imports: a test that reads a file by a path "
        "that is not a string literal, through import.meta.glob or ?raw, or reads a .ts or .tsx file under front/src "
        "it does not import, runs on every related run (FRONT_READS_SOURCE)")


def test_a_read_of_a_source_the_test_does_not_import_or_by_a_path_built_at_run_time_counts_as_reading_the_sources():
    planted = ROOT / "front/src/panes/staff/planted.test.tsx"

    def reads(*lines):
        return reads_the_sources(planted, "\n".join(lines))

    assert not reads('import { readFileSync } from "node:fs";', 'import { WargameEditor } from "./WargameEditor";',
                     'readFileSync("src/panes/staff/WargameEditor.tsx", "utf-8");',
                     'readFileSync(`../wargames/${name}/wargame.json`, "utf-8");', 'readFileSync("src/theme/tokens.css", "utf-8");')
    assert reads('import { readFileSync } from "node:fs";', 'readFileSync("src/pages/staff/Range.tsx", "utf-8");')
    assert reads('import { readdirSync } from "node:fs";', 'readdirSync("src/pages/staff");')
    assert reads('import { readFileSync } from "node:fs";', 'readFileSync(join(SRC, "wargame.ts"), "utf-8");')
    assert reads('import { readFileSync } from "node:fs";', 'readFileSync("../platform/cr/urls.py", "utf-8");')
    assert reads('const sources = import.meta.glob("./**/*.ts");')


def test_every_file_outside_front_that_a_front_test_reads_reaches_the_front_run():
    read = re.compile(r"""readFileSync\(\s*[`"']\.\./([^`"']+)[`"']""")
    paths = sorted({re.sub(r"\$\{[^}]+\}", wargame, found) for test in (ROOT / "front/src").rglob("*.test.ts*")
                    for found in read.findall(test.read_text()) for wargame in ("w1", "w2")})

    assert "platform/cr/config.py" in paths and "wargames/w2/wargame.json" in paths
    assert [path for path in paths if not selector.reaches_front(path)] == []


def test_a_data_file_a_requested_view_reads_selects_the_test_requesting_it(repo):
    root = repo({
        **SMALL,
        "platform/cr/__init__.py": "",
        "platform/cr/urls.py": (
            "from django.urls import path\n\nfrom match import views\nfrom training.content import views as content\n\n"
            "urlpatterns = [\n    path(\"api/show/\", views.show),\n"
            "    path(\"api/wargames/<str:name>/\", content.wargame),\n]\n"
        ),
        "platform/training/__init__.py": "",
        "platform/training/content/__init__.py": "",
        "platform/training/content/views.py": (
            "from pathlib import Path\n\n\ndef wargame(request, name):\n"
            "    return (Path('wargames') / name / 'wargame.json').read_text()\n"
        ),
        "wargames/w1/wargame.json": "{}\n",
        "platform/tests/test_wargame_api.py": (
            "def test_wargame(client):\n    assert client.get(f\"/api/wargames/{'w1'}/\")\n"
        ),
        "platform/tests/test_show_api.py": (
            "def test_show(client):\n    assert client.get(\"/api/show/?all=1\")\n"
        ),
    })

    chosen = selector.select(root, {"wargames/w1/wargame.json": "M"})

    assert "test_wargame_api.py" in selected(chosen)
    assert "test_show_api.py" not in selected(chosen), (
        "the API test requests a view that reads no wargame file"
    )


def test_reading_a_python_file_as_text_does_not_pull_in_what_it_imports(repo):
    root = repo({
        **SMALL,
        "platform/tests/test_seams.py": (
            "from pathlib import Path\n\ndef test_views_is_short():\n"
            "    assert Path('match/views.py').read_text()\n"
        ),
    })

    reaches_views = selector.select(root, {"platform/match/views.py": "M"})
    reaches_topology = selector.select(root, {"platform/topology.py": "M"})

    assert "test_seams.py" in selected(reaches_views)
    assert "test_seams.py" not in selected(reaches_topology)


def test_a_file_no_test_reaches_falls_back_to_the_whole_unit_suite(repo):
    root = repo({**SMALL, "deploy/nginx/extra.conf": "server {}\n"})

    chosen = selector.select(root, {"deploy/nginx/extra.conf": "M"})

    assert chosen.unmapped == ["deploy/nginx/extra.conf"]
    assert selector.plan_lines(chosen)[0] == "unit full"


def test_the_unit_conftest_runs_the_whole_unit_suite(repo):
    root = repo({**SMALL, "platform/tests/conftest.py": "import pytest\n"})

    chosen = selector.select(root, {"platform/tests/conftest.py": "M"})

    assert chosen.unit_kind == "full"


def test_a_deleted_module_selects_the_tests_still_importing_it(repo):
    root = repo(SMALL)
    (root / "platform/scoreboard.py").unlink()
    git(root, "add", "-A")

    chosen = selector.select(root, {"platform/scoreboard.py": "D"})

    assert selected(chosen) == ["test_scoreboard.py"]


def test_a_range_facing_change_no_acceptance_test_names_needs_all_acceptance(repo):
    root = repo({**SMALL, "test/test_sample.py": "def test_sample():\n    pass\n"})

    chosen = selector.select(root, {"platform/topology.py": "M"})

    assert chosen.acceptance_kind == "full" and chosen.acceptance_whole == ["platform/topology.py"]


def test_an_acceptance_test_is_chosen_by_the_file_it_names(repo):
    root = repo({
        **SMALL,
        "deploy/suricata/rules/local.rules": "alert http any any -> any any (sid:1;)\n",
        "test/conftest.py": "import pytest\n",
        "test/test_rules.py": "RULES = 'deploy/suricata/rules/local.rules'\n\ndef test_rules():\n    pass\n",
        "test/test_sample.py": "def test_sample():\n    pass\n",
        "platform/tests/test_rule_file.py": "def test_rules():\n    assert 'local.rules'\n",
    })

    chosen = selector.select(root, {"deploy/suricata/rules/local.rules": "M"})

    assert chosen.acceptance_kind == "some"
    assert sorted(chosen.acceptance) == ["test/test_rules.py"]
    assert selector.plan_lines(chosen) == [
        "unit some", "unit-file tests/test_rule_file.py",
        "acceptance some", "acceptance-module test_rules", "front no",
    ]


def test_the_acceptance_conftest_reaches_every_acceptance_test(repo):
    root = repo({
        **SMALL,
        "test/conftest.py": "pytest_plugins = [\"shared_rounds\"]\n",
        "test/shared_rounds.py": "import pytest\n",
        "test/test_a.py": "def test_a():\n    pass\n",
        "test/test_b.py": "def test_b():\n    pass\n",
    })

    chosen = selector.select(root, {"test/shared_rounds.py": "M"})

    assert sorted(chosen.acceptance) == ["test/test_a.py", "test/test_b.py"]


def test_the_changed_files_are_the_commits_since_the_base_and_the_uncommitted_ones(repo):
    root = repo(SMALL)
    base = git(root, "rev-parse", "HEAD").decode().strip()
    write(root, {"platform/topology.py": "def layout():\n    return [1]\n"})
    git(root, "commit", "-qam", "change")
    write(root, {"platform/scoreboard.py": "def standings():\n    return {1: 1}\n", "platform/new.py": ""})

    since = selector.changed_files(root, base)
    committed = selector.changed_files(root, f"{base}..HEAD")

    assert since == {"platform/new.py": "A", "platform/scoreboard.py": "M", "platform/topology.py": "M"}
    assert committed == {"platform/topology.py": "M"}


def test_a_docs_only_change_runs_no_test_and_passes(repo):
    root = repo(SMALL)
    for script in ("verify", "select-tests"):
        (root / "bin").mkdir(exist_ok=True)
        shutil.copy(ROOT / "bin" / script, root / "bin" / script)
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/python").symlink_to(sys.executable)
    write(root, {".gitignore": ".venv\n"})
    git(root, "add", "-A")
    git(root, "commit", "-qm", "tools")
    base = git(root, "rev-parse", "HEAD").decode().strip()
    write(root, {"README.md": "# range, documented\n"})

    done = subprocess.run(
        [str(root / "bin/verify"), "--changed", base],
        capture_output=True, text=True, timeout=120,
        env={**os.environ, "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin"},
    )

    assert "docs only — no tests" in done.stdout, done.stdout + done.stderr
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_docs_change_selects_the_test_that_reads_every_tracked_file(repo):
    root = repo({**SMALL, "platform/tests/seams/test_replaced_forms.py": "def test_forms():\n    assert True\n"})

    chosen = selector.select(root, {"docs/STATE.md": "M"})

    assert not chosen.docs_only
    assert "platform/tests/seams/test_replaced_forms.py" in chosen.unit
    assert "unit-file tests/seams/test_replaced_forms.py" in selector.plan_lines(chosen)


def test_a_code_change_selects_the_test_that_reads_every_tracked_file_and_an_unreached_file_still_runs_all(repo):
    root = repo({**SMALL, "platform/tests/test_old_tree_gone.py": "def test_tree():\n    assert True\n",
                 "platform/orphan.py": "VALUE = 1\n"})

    reached = selector.select(root, {"platform/topology.py": "M"})
    unreached = selector.select(root, {"platform/orphan.py": "M"})

    assert "platform/tests/test_old_tree_gone.py" in reached.unit
    assert "platform/tests/test_topology.py" in reached.unit and not reached.unmapped
    assert unreached.unmapped == ["platform/orphan.py"] and unreached.unit_kind == "full"


def test_a_docs_change_selects_a_test_that_names_that_document(repo):
    root = repo({**SMALL, "platform/tests/test_state_doc.py": (
        "STATE = 'docs/STATE.md'\n\ndef test_state_named():\n    assert STATE\n")})

    chosen = selector.select(root, {"docs/STATE.md": "M"})

    assert "platform/tests/test_state_doc.py" in chosen.unit
    assert "platform/tests/test_topology.py" not in chosen.unit


def test_a_document_named_only_inside_a_test_s_data_selects_no_test_and_a_script_the_test_runs_still_does(repo):
    root = repo({**SMALL, "platform/tests/test_reply_hook.py": (
        "REPLY = \"\"\"| doc | what changed |\n|---|---|\n| docs/STATE.md | rewritten |\n\"\"\"\n\n"
        "def test_reply():\n    assert REPLY\n"),
        "platform/tests/test_state_script.py": (
            "import subprocess\nimport sys\n\nSCRIPT = \"\"\"\nfrom pathlib import Path\n"
            "print(Path('docs/STATE.md').read_text())\n\"\"\"\n\n"
            "def test_state_read():\n    subprocess.run([sys.executable, '-c', SCRIPT], check=True)\n")})

    chosen = selector.select(root, {"docs/STATE.md": "M"})

    assert "platform/tests/test_reply_hook.py" not in chosen.unit, (
        "the test hands that text to the code under test; it never reads docs/STATE.md")
    assert "platform/tests/test_state_script.py" in chosen.unit, (
        "the Python script the test runs reads docs/STATE.md")


def test_a_migration_change_runs_the_whole_unit_suite(repo):
    root = repo({
        **SMALL,
        "platform/training/__init__.py": "",
        "platform/training/migrations/__init__.py": "",
        "platform/training/migrations/0001_initial.py": "from django.db import migrations\n",
    })

    chosen = selector.select(root, {"platform/training/migrations/0001_initial.py": "M"})

    assert chosen.unit_kind == "full" and chosen.unit_whole == ["platform/training/migrations/0001_initial.py"], (
        "a test that runs a migration names it by its app and number ('training', '0028_wargame_versions') or "
        "imports it with import_module, and neither names the migration's file")
    assert chosen.unmapped == []


def test_a_script_a_test_runs_keeps_its_links_written_as_an_f_string_or_in_shell_and_an_f_string_reply_does_not(repo):
    root = repo({
        **SMALL,
        "bin/show-state": "#!/bin/sh\ncat docs/STATE.md\n",
        "platform/tests/test_fstring_script.py": (
            "import subprocess\nimport sys\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve().parents[2]\n"
            "SCRIPT = f\"\"\"\nfrom pathlib import Path\nprint(Path('{ROOT}/docs/STATE.md').read_text())\n\"\"\"\n\n\n"
            "def test_state_read():\n    subprocess.run([sys.executable, '-c', SCRIPT], check=True)\n"
        ),
        "platform/tests/test_written_script.py": (
            "import subprocess\nimport sys\nfrom pathlib import Path\n\n"
            "PLATFORM = Path(__file__).resolve().parents[1]\nEXPECTED = {}\n"
            "SCRIPT = f\"\"\"\nimport sys\nsys.path.insert(0, '{PLATFORM}')\n"
            "exec(open('{PLATFORM}/scoreboard.py').read())\nassert standings() == {EXPECTED}\n\"\"\"\n\n\n"
            "def test_standings_in_a_child(tmp_path):\n    (tmp_path / 'run.py').write_text(SCRIPT)\n"
            "    subprocess.run([sys.executable, str(tmp_path / 'run.py')], check=True)\n"
        ),
        "platform/tests/test_shell_script.py": (
            "import subprocess\n\nSTEPS = \"\"\"set -e\ncd \"$1\"\nbin/show-state\n\"\"\"\n\n\n"
            "def test_state_shown():\n"
            "    subprocess.run([\"bash\", \"-c\", \"set -u\\n\" + STEPS, \"-\", \".\"], check=True)\n"
        ),
        "platform/tests/test_shell_helper.py": (
            "import subprocess\n\nSHOWN = 'set -e\\ncd \"$1\"\\nbin/show-state\\n'\n"
            "SCORED = 'set -e\\npython3 platform/scoreboard.py\\n'\n\n\n"
            "def shell(script, folder='.'):\n    subprocess.run(['sh', '-c', script, '-', folder], check=True)\n\n\n"
            "def test_state_shown():\n    shell(SHOWN)\n\n\n"
            "def test_scoreboard_run():\n    shell(folder='.', script=SCORED)\n"
        ),
        "platform/tests/test_fstring_reply.py": (
            "CHANGE = 'rewritten'\n"
            "REPLY = f\"\"\"| doc | what changed |\n|---|---|\n| docs/STATE.md | {CHANGE} |\n\"\"\"\n\n\n"
            "def test_reply():\n    assert REPLY\n"
        ),
    })

    documented = selected(selector.select(root, {"docs/STATE.md": "M"}))
    scored = selected(selector.select(root, {"platform/scoreboard.py": "M"}))
    shown = selector.select(root, {"bin/show-state": "M"})

    assert "test_fstring_script.py" in documented, (
        "the f-string's pieces do not parse alone, but the script they make with each placeholder as a name does")
    assert "test_written_script.py" in scored, (
        "the f-string script the test writes and runs execs scoreboard.py; a placeholder where code goes must "
        "become a name for the script to parse")
    assert "test_shell_script.py" in documented and "test_shell_script.py" in selected(shown), (
        "the shell script handed to bash -c runs bin/show-state, which reads docs/STATE.md")
    assert shown.unit_whole == []
    assert "test_shell_helper.py" in selected(shown) and "test_shell_helper.py" in scored, (
        "the helper hands its script parameter to sh -c, and the test calls it with SHOWN by position and with "
        "SCORED by name")
    assert "test_fstring_reply.py" not in documented, "the reply's table stays data with its placeholder filled in"


def test_a_change_to_the_unit_tests_pytest_settings_runs_the_whole_unit_suite_and_no_acceptance_test(repo):
    root = repo({**SMALL, "platform/pytest.ini": "[pytest]\naddopts = --no-migrations\n",
                 "test/test_sample.py": "def test_sample():\n    pass\n"})

    chosen = selector.select(root, {"platform/pytest.ini": "M"})

    assert chosen.unit_kind == "full" and chosen.acceptance_kind == "none", (
        "platform/pytest.ini sets how the unit tests run; the acceptance tests in test/ read their own settings")


def test_a_script_loaded_at_run_time_is_followed_like_an_import(repo):
    root = repo({
        **SMALL,
        "bin/cloud": (
            "#!/usr/bin/env python3\nfrom importlib.machinery import SourceFileLoader\nfrom pathlib import Path\n\n"
            "ROOT = Path(__file__).resolve().parent.parent\nREBUILD = ROOT / \"bin/platform-rebuild\"\n\n\n"
            "def rebuild():\n    return SourceFileLoader(\"platform_rebuild\", str(REBUILD)).load_module()\n"
        ),
        "bin/platform-rebuild": (
            "#!/usr/bin/env python3\nimport importlib.util\nfrom pathlib import Path\n\n"
            "ROOT = Path(__file__).resolve().parent.parent\nLOADER = ROOT / \"platform/sandbox/cloud_config.py\"\n\n\n"
            "def config():\n    return importlib.util.spec_from_file_location(\"cr_cloud\", LOADER)\n"
        ),
        "platform/sandbox/__init__.py": "",
        "platform/sandbox/cloud_config.py": "def load():\n    return {}\n",
        "platform/tests/test_cloud_command.py": (
            "from importlib.machinery import SourceFileLoader\nfrom pathlib import Path\n\n"
            "ROOT = Path(__file__).resolve().parents[2]\nCOMMAND = ROOT / \"bin/cloud\"\n\n\n"
            "def test_cloud():\n    assert SourceFileLoader(\"cr_cloud_command\", str(COMMAND))\n"
        ),
    })

    rebuilt = selector.select(root, {"bin/platform-rebuild": "M"})
    configured = selector.select(root, {"platform/sandbox/cloud_config.py": "M"})

    assert "test_cloud_command.py" in selected(rebuilt), (
        "the test loads bin/cloud, which loads bin/platform-rebuild when it runs")
    assert "test_cloud_command.py" in selected(configured), (
        "bin/platform-rebuild loads platform/sandbox/cloud_config.py when it runs")


def test_a_model_or_migration_change_selects_the_three_tests_that_migrate(repo):
    root = repo({
        **SMALL,
        "platform/training/__init__.py": "",
        "platform/training/models.py": "from django.db import models\n\n\nclass Wargame(models.Model):\n    pass\n",
        "platform/training/migrations/__init__.py": "",
        "platform/training/migrations/0001_initial.py": "from django.db import migrations\n",
        "platform/tests/test_migrations_complete.py": (
            "from django.core.management import call_command\n\n\n"
            "def test_complete():\n    call_command('makemigrations', check=True, dry_run=True)\n"
        ),
        "platform/tests/test_store_postgres.py": "def test_migrated():\n    assert True\n",
        "platform/tests/users/test_first_account.py": "def test_seeded():\n    assert True\n",
    })
    migrating = ["test_first_account.py", "test_migrations_complete.py", "test_store_postgres.py"]

    for changed in ("platform/training/models.py", "platform/training/migrations/0001_initial.py"):
        chosen = selector.select(root, {changed: "M"})
        assert [name for name in migrating if name not in selected(chosen)] == [], (
            f"the unit tests build their store from the models, so only these three run {changed} "
            "through Django's migrations, which no import shows")
    assert set(migrating).isdisjoint(selected(selector.select(root, {"platform/scoreboard.py": "M"})))


def test_every_test_that_lists_the_tracked_files_runs_on_every_change():
    listing = sorted(str(path.relative_to(ROOT)) for path in (ROOT / "platform/tests").rglob("test_*.py")
                     if '"git", "ls' + '-files"' in path.read_text(encoding="utf-8"))
    assert listing == sorted(selector.EVERY_FILE_READERS)
