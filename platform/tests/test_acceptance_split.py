import importlib.util
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def loaded(monkeypatch, name, path):
    for place in (ROOT, ROOT / "test"):
        monkeypatch.syspath_prepend(str(place))
    loader = SourceFileLoader(name, str(ROOT / path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    monkeypatch.setitem(sys.modules, name, module)
    loader.exec_module(module)
    return module


@pytest.fixture
def acceptance(monkeypatch):
    return loaded(monkeypatch, "acceptance_run", "bin/acceptance")


@pytest.mark.parametrize("workers", [1, 2, 4])
@pytest.mark.parametrize("only", [None, {"test_w1_alerts", "test_rule_changes", "test_origin_placement"}])
def test_every_asked_module_runs_once_beside_the_modules_it_shares_a_session_with(acceptance, workers, only):
    alongside, waiting = acceptance.plan(workers, only=only)
    where = [(module, process.name) for process in alongside + waiting for module in process.modules]

    assert sorted(module for module, _ in where) == sorted(only or acceptance.modules())
    opened_by = {}
    for module, process in where:
        for session in acceptance.shared_by_module()[module]:
            opened_by.setdefault(session, set()).add(process)
    assert only or opened_by["full_run"]
    assert {session: names for session, names in opened_by.items() if len(names) > 1} == {}


def test_a_module_is_named_by_its_file_or_its_name_and_an_unknown_one_stops_the_run(acceptance, capsys):
    assert acceptance.requested_modules("test/test_rule_changes.py, test_w1_alerts") == {"test_rule_changes", "test_w1_alerts"}

    assert acceptance.main(["--only", "test_rule_changes,test_no_such_module"]) == 2
    assert "test_no_such_module" in capsys.readouterr().out


@pytest.mark.parametrize("second,passed", [("assert True", True), ("assert False", False), ("import nothing_here", False)])
def test_the_run_is_green_only_when_every_process_passed(acceptance, monkeypatch, tmp_path, second, passed):
    (tmp_path / "test_first.py").write_text("def test_it():\n    assert True\n")
    (tmp_path / "test_second.py").write_text(f"def test_it():\n    {second}\n")
    tidied = []
    monkeypatch.delenv("DJANGO_SETTINGS_MODULE", raising=False)
    monkeypatch.setenv("CR_ACCEPTANCE_ALLOCATIONS", str(tmp_path / "allocations"))
    monkeypatch.setenv("CR_ACCEPTANCE_PROBLEMS", str(tmp_path / "problems"))
    monkeypatch.setattr(acceptance.tempfile, "mkdtemp", lambda prefix: str(tmp_path))
    monkeypatch.setattr(acceptance, "TESTS", tmp_path)
    monkeypatch.setattr(acceptance, "LOCK", tmp_path / "acceptance.lock")
    monkeypatch.setattr(acceptance, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(acceptance, "open_rounds", lambda platform: [])
    monkeypatch.setattr(acceptance, "tidied", lambda *asked: tidied.append(asked) or "tidied")
    monkeypatch.setattr(acceptance, "plan", lambda workers, only: (
        [], [acceptance.Process(name, "worker", [name]) for name in ("test_first", "test_second")]))

    assert (acceptance.main(["--workers", "2", "--only", "test_rule_changes"]) == 0) is passed
    assert bool(tidied) is passed


def test_the_run_deletes_the_problems_it_played_and_no_other_after_their_rounds(monkeypatch, tmp_path, acceptance):
    plays = loaded(monkeypatch, "acceptance_plays", "test/plays.py")
    allocations, problems, asked = tmp_path / "allocations", tmp_path / "problems", []
    allocations.write_text("5\n")
    monkeypatch.setenv("CR_ACCEPTANCE_PROBLEMS", str(problems))
    monkeypatch.setattr(plays, "operator", lambda: "operator")
    standing = {"id": 8, "wargame": "w2", "title": "Acceptance w2"}
    answers = {"staff_problems": [{**standing, "id": 9, "title": "Somebody's"}, standing],
               "staff_problem_create": {"problem": {"id": 7}}, "staff_problem": {"problem": {"revision": 3}}}
    monkeypatch.setattr(plays, "ask", lambda operation, client, body=None, **named: plays.Answer(
        200, answers.get(operation, {}), {}))
    monkeypatch.setattr(acceptance.subprocess, "run", lambda argv, **options: asked.append(argv[1:]))
    monkeypatch.setattr(acceptance.signin, "signed_in", lambda url, timeout: "operator")
    monkeypatch.setattr(acceptance.rest, "request", lambda session, operation, **named: (
        asked.append((operation, named)) or SimpleNamespace(status_code=409 if named == {"problem_id": 8} else 204)))
    for wargame in ("w1", "w2", "w1"):
        plays.problem_of(plays.acceptance_setup(wargame))

    said = acceptance.tidied("http://platform", allocations, problems)

    assert asked == [[str(ROOT / "bin/prune"), "--ids", str(allocations), "--apply"],
                     ("staff_problem_delete", {"problem_id": 7}), ("staff_problem_delete", {"problem_id": 8})]
    assert said == "problems the tests played: 1 deleted, still there [8]"
