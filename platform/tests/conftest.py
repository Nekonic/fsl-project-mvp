import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

os.environ["CR_SITE_DOMAIN"] = "range.fsl.aps.or.kr"
PASSWORD = "plain-placeholder-41"
CALLER = "203.0.113.7"
INSIDE_CALLER = "10.20.0.7"


@functools.cache
def example_documents() -> tuple[tuple[str, dict], ...]:
    folders = sorted((REPO_ROOT / "wargames").glob("w*/wargame.json"), key=lambda path: int(path.parent.name[1:]))
    return tuple((path.parent.name, json.loads(path.read_text(encoding="utf-8"))) for path in folders)


def site_certificate(folder: Path, domain: str = os.environ["CR_SITE_DOMAIN"]):
    from sandbox import edge

    subprocess.run(["sh", REPO_ROOT / "platform/range-certificate.sh"], check=True, capture_output=True, timeout=60,
                   env={**os.environ, "CR_RANGE_TLS_DIR": str(folder), "CR_SITE_DOMAIN": domain})
    return edge.held_certificate(str(folder))


def example_targets() -> dict[str, dict]:
    return {wargame: document["document"] for wargame, document in example_documents()}


def pytest_configure(config):
    config.addinivalue_line("markers", "waits_for_the_range_s_logs: the judge and a close ask Elasticsearch whether "
                            "the range's logs reached the end, as live")


def pytest_sessionstart(session):
    from sandbox import targets
    from training.round import deadlines, due, notices

    targets.provide(example_targets)
    assert set(deadlines.handlers) == set(deadlines.KINDS), (
        f"{due.__name__} and {notices.__name__} handle every kind of timer the platform arms, as in cr/wsgi.py")


@pytest.fixture(autouse=True)
def targets_from_the_example_documents():
    from sandbox import targets

    before = targets.provide(example_targets)
    yield
    targets.provide(before)


def uses_the_store(request) -> str | None:
    names = set(request.fixturenames)
    marker = request.node.get_closest_marker("django_db")
    if "transactional_db" in names or (marker and marker.kwargs.get("transaction")):
        return "transactional_db"
    if "db" in names or marker:
        return "db"
    return None


@pytest.fixture(autouse=True)
def background_work_done_at_once(monkeypatch):
    from training import background

    monkeypatch.setattr(background, "run", background.done)


@pytest.fixture
def background_held(monkeypatch):
    from training import background

    waiting = []
    monkeypatch.setattr(background, "run", lambda name, work: waiting.append((name, work)))
    return waiting


@pytest.fixture(autouse=True)
def example_wargames(request):
    store = uses_the_store(request)
    if store is None or request.node.get_closest_marker("no_example_wargames"):
        yield
        return
    request.getfixturevalue(store)
    from training.content import wargames
    from training.models import WargameVersion

    wargames.forget()
    for _, document in example_documents():
        wargames.import_document(document)
    WargameVersion.objects.update(check_state=wargames.PASSED)
    wargames.forget()
    yield
    wargames.forget()


@pytest.fixture(autouse=True)
def forget_kept_ranges():
    yield
    kept = sys.modules.get("sandbox.substrate")
    if kept is not None:
        kept.forget()


@pytest.fixture(autouse=True)
def no_real_terminal_servers(monkeypatch):
    import subprocess

    monkeypatch.setattr("sandbox.terminals.runner",
                        lambda argv, **given: subprocess.CompletedProcess(argv, 1, b"", b"no server running"))


@pytest.fixture(autouse=True)
def forget_armed_timers():
    yield
    deadlines = sys.modules.get("training.round.deadlines")
    if deadlines is not None:
        deadlines.timers.clear()
        deadlines.deleting_since.clear()
        deadlines.said_ready.clear()


@pytest.fixture(autouse=True)
def judge_with_no_wait_for_the_range_s_logs(request, settings, monkeypatch):
    settings.LOGS_WAIT_SECONDS = 0
    if uses_the_store(request) and request.node.get_closest_marker("waits_for_the_range_s_logs") is None:
        from training.round import lifecycle

        monkeypatch.setattr(lifecycle, "logs_caught_up", lambda found: True)


@pytest.fixture(autouse=True)
def passwords_hashed_with_md5_first(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher", *settings.PASSWORD_HASHERS]


@pytest.fixture(autouse=True)
def forget_settled_reads():
    yield
    lifecycle = sys.modules.get("training.round.lifecycle")
    if lifecycle is not None:
        lifecycle.settled.clear()
        lifecycle.logs_unseen_at = None


@pytest.fixture(autouse=True)
def forget_slots_configured_ahead():
    yield
    slot_builds = sys.modules.get("sandbox.slot_builds")
    if slot_builds is not None:
        slot_builds.configured_ahead.clear()


@pytest.fixture
def forget_counts():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def browser(db, forget_counts):
    from rest_framework.test import APIClient

    return APIClient(REMOTE_ADDR=CALLER)


@pytest.fixture
def inside(db, forget_counts):
    from rest_framework.test import APIClient

    return APIClient(REMOTE_ADDR=INSIDE_CALLER)


@pytest.fixture
def make_user(db):
    from django.contrib.auth import get_user_model

    def made(username: str, *, staff: bool = False, active: bool = True):
        return get_user_model().objects.create_user(username=username, password=PASSWORD, is_staff=staff,
                                                    is_active=active)

    return made


@pytest.fixture
def staff(make_user):
    return make_user("operator", staff=True)


@pytest.fixture
def learner(make_user):
    return make_user("learner")


@pytest.fixture
def as_staff(browser, staff):
    browser.force_authenticate(staff)
    return browser


@pytest.fixture
def as_learner(browser, learner):
    browser.force_authenticate(learner)
    return browser
