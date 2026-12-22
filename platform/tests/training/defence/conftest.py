import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from testing import fakerange
from testing.fakes import FakeElastic
from telemetry.models import Detection
from tests import examples, rounds
from training.defence import rules
from training.models import Mistake, RuleSet

HTTP = "/etc/nginx/defence/http.conf"
SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"
DETECTION_ONLY = "SecRuleEngine DetectionOnly\n"
BASELINE = fakerange.SENSOR_BASELINE
SEARCH_RULE = 'alert http any any -> any any (msg:"SQL injection in search"; sid:1001; rev:1;)\n'
LOGIN_RULE = 'alert http any any -> any any (msg:"SQL login bypass"; sid:1002; rev:1;)\n'
RECORDED = {"board-normal-search": {"method": "GET", "path": "/search/?q=hello"},
            "board-sqli-search": {"method": "GET", "path": "/search/?q=%27+or+1%3D1--"},
            "board-sqli-login-bypass": {"method": "POST", "path": "/accounts/login/", "body": "username=admin%27--"}}


@pytest.fixture
def cyber_range(tmp_path, settings, monkeypatch):
    settings.CR_PROBES = tmp_path / "probes"
    probes = settings.CR_PROBES / "w1" / "v1"
    probes.mkdir(parents=True)
    cases = {case["name"]: "tool" in case for case in examples.cases("w1")}
    (probes / "manifest.json").write_text(json.dumps({"cases": {case: {"marker": f"probe-{case}"} for case in cases}}))
    for case, tool in cases.items():
        (probes / f"{case}.pcap").write_bytes(case.encode())
        if tool:
            continue
        request = {"host": "w1.range.fsl.aps.or.kr", **RECORDED.get(case, {"method": "GET", "path": f"/{case}/"})}
        (probes / f"{case}.request.json").write_text(json.dumps(request))
        (probes / f"{case}.response.json").write_text(json.dumps({"status": 200, "body": "ok"}))
    monkeypatch.setattr("cr.config.SUBSTRATE", "testing.fakerange.connect")
    monkeypatch.setenv("CR_JUMP_DIR", str(tmp_path / "jump"))
    monkeypatch.setenv("CR_JUMP_HOST", "jump.range.test")
    made = fakerange.DefenceRange()
    made.runner("sensor").rules = BASELINE
    fakerange.HELD["range"] = made
    yield made
    fakerange.HELD.clear()


def another_round(problem, user):
    found = rounds.opened(problem, opened_by=user)
    rounds.playing(found, "defence", user=user)
    for engine, files in (("ids", {"local.rules": LOGIN_RULE}), ("waf", {HTTP: "deny 192.0.2.99;\n"})):
        for number, source in ((1, "setup"), (2, "terminal"), (3, "terminal")):
            RuleSet.objects.create(round=found, engine=engine, version=number, files=files, sha=f"{number}",
                                   source=source, applied_at=found.started + timedelta(seconds=number))
    for number in (2, 3):
        Mistake.objects.create(round=found, side="defence", kind="customer_denied", engine="waf", version=number,
                               sha=f"{number}", addresses=["192.0.2.99"],
                               at=found.started + timedelta(seconds=number))
    Detection.objects.create(round=found, detection_id="another round's", engine="waf", rule="1001", blocked=True,
                             timestamp=found.started, src_ip="203.0.113.50")
    return found


@pytest.fixture
def w1_round(db, cyber_range, learner, make_user):
    problem, other = rounds.problem(), make_user("another-defender")
    another_round(problem, other)
    found = rounds.opened(problem, opened_by=learner)
    another_round(problem, other)
    return found


@pytest.fixture
def defender(w1_round, learner):
    return rounds.playing(w1_round, "defence", user=learner)


@pytest.fixture
def as_defender(browser, defender, learner):
    browser.force_authenticate(learner)
    return browser


@pytest.fixture
def started(w1_round, defender):
    rules.apply_posture(w1_round)
    return w1_round


@pytest.fixture
def es():
    found = FakeElastic()
    with patch("telemetry.elastic.requests.post", found.post):
        yield found


@pytest.fixture
def at():
    return datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=5)


def url(found, tail):
    return f"/api/rounds/{found.pk}/defence/{tail}"
