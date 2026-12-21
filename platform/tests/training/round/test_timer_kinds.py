import ast
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from training.round import deadlines

PLATFORM = Path(__file__).resolve().parents[3]


def served_modules() -> list[str]:
    tree = ast.parse((PLATFORM / "cr/wsgi.py").read_text(encoding="utf-8"))
    named = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and (PLATFORM / node.module.split(".")[0]).is_dir():
            for alias in node.names:
                inner = PLATFORM.joinpath(*node.module.split("."), f"{alias.name}.py")
                named.append(f"{node.module}.{alias.name}" if inner.is_file() else node.module)
        elif isinstance(node, ast.Import):
            named += [alias.name for alias in node.names if (PLATFORM / alias.name.split(".")[0]).is_dir()]
    return sorted(set(named))


HANDLED_WHEN_SERVED = """
import importlib, json, os, sys
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "cr.settings")
import django
django.setup()
for name in sys.argv[1:]:
    importlib.import_module(name)
from training.round import deadlines
print(json.dumps({"kinds": sorted(deadlines.KINDS), "handled": sorted(deadlines.handlers)}))
"""


def test_the_serving_process_imports_a_handler_for_every_timer_kind():
    served = served_modules()

    ran = subprocess.run([sys.executable, "-c", HANDLED_WHEN_SERVED, *served], cwd=PLATFORM, capture_output=True,
                         text=True, timeout=120)

    assert ran.returncode == 0, ran.stderr[-2000:]
    said = json.loads(ran.stdout.strip().splitlines()[-1])
    assert said["kinds"] and said["handled"] == said["kinds"], (
        "a kind of timer the platform arms has no handler once the modules cr/wsgi.py imports are loaded, so the "
        f"timer would be refused when it is armed: {sorted(set(said['kinds']) - set(said['handled']))}")


def test_a_timer_of_a_kind_with_no_handler_is_refused_when_it_is_armed():
    key = ("kind-nothing-handles", 7)

    with pytest.raises(LookupError):
        deadlines.arm_at(key, datetime.now(UTC) + timedelta(minutes=1))

    assert key not in deadlines.timers.keys()


def test_a_handler_is_only_taken_for_a_kind_the_platform_arms():
    with pytest.raises(LookupError):
        deadlines.handles("kind-nothing-arms", lambda: None)

    assert "kind-nothing-arms" not in deadlines.handlers


def test_an_armed_timer_calls_the_handler_of_its_kind_with_the_rest_of_its_key(monkeypatch):
    called = []
    monkeypatch.setitem(deadlines.handlers, deadlines.EXPIRY, lambda allocation_id: called.append(allocation_id))
    key = deadlines.expiry(41)

    deadlines.arm_at(key, datetime.now(UTC) - timedelta(seconds=1))
    deadlines.timers.armed[key][2]()

    assert called == [41]
    deadlines.timers.cancel(key)
