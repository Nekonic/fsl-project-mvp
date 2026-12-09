import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from cr.config import RANGE_TEMPLATE
from testing import fakerange
from testing.fakes import FakeElastic, Sensor
from tests import rounds

REPO = Path(__file__).resolve().parents[4]
RECORDED = {
    "board-sqli-search": {"method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": "/search/?q=%27+or+1%3D1--"},
    "board-sqli-login-bypass": {"method": "POST", "host": "w1.range.fsl.aps.or.kr", "path": "/accounts/login/",
                                "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                                "body": "username=admin%27--&password=x"},
    "board-normal-search": {"method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": "/search/?q=hello"},
    "board-normal-search-with-apostrophe": {"method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": "/search/?q=it%27s"},
    "board-normal-post-list": {"method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": "/"},
    "board-normal-sort": {"method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": "/?sort=title"},
    "board-normal-search-korean": {"method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": "/search/?q=%ED%95%9C"},
    "board-normal-comment": {"method": "POST", "host": "w1.range.fsl.aps.or.kr", "path": "/posts/1/comments/",
                             "headers": {"Content-Type": "application/x-www-form-urlencoded"}, "body": "body=thanks"},
    "board-normal-comment-orm-order": {"method": "POST", "host": "w1.range.fsl.aps.or.kr", "path": "/posts/1/comments/",
                                       "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                                       "body": "body=order_by%28%27-created_at%27%29"},
    "board-normal-comment-sql-join": {"method": "POST", "host": "w1.range.fsl.aps.or.kr", "path": "/posts/1/comments/",
                                      "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                                      "body": "body=LEFT+JOIN+COUNT"},
    "board-normal-comment-template": {"method": "POST", "host": "w1.range.fsl.aps.or.kr", "path": "/posts/1/comments/",
                                      "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                                      "body": "body=%7B%7B+post.body%7Clinebreaksbr+%7D%7D"},
    "board-normal-login-jiwoo": {"method": "POST", "host": "w1.range.fsl.aps.or.kr", "path": "/accounts/login/",
                                 "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                                 "body": "username=jiwoo&password=jiwoo1234"},
    "board-normal-login-minseo": {"method": "POST", "host": "w1.range.fsl.aps.or.kr", "path": "/accounts/login/",
                                  "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                                  "body": "username=minseo&password=minseo1234"},
    "board-normal-post-detail": {"method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": "/posts/3/"},
}
TOOL_RECORDED = ("board-sqli-orderby-sqlmap",)
SEARCH_RULE = 'alert http any any -> any any (msg:"SQL injection in search"; sid:1001; rev:1;)\n'
LOGIN_RULE = 'alert http any any -> any any (msg:"SQL login bypass"; sid:1002; rev:1;)\n'
BASELINE = "alert http any any -> any any (msg:\"baseline\"; sid:9000001; rev:1;)\n"
SECOND_SENSOR = {"node": "cr-infra", "container": "sensor2", "roles": ["sensor2"],
                 "rules": "/var/lib/suricata/rules/second.rules", "reload": "suricatasc -c reload-rules"}


def copied_source(into: Path) -> Path:
    for folder in sorted((REPO / "wargames").iterdir()):
        if (folder / "wargame.yaml").is_file():
            (into / "wargames" / folder.name).mkdir(parents=True)
            for name in ("wargame.yaml", "objectives.yaml"):
                if (folder / name).is_file():
                    shutil.copy(folder / name, into / "wargames" / folder.name / name)
    shutil.copytree(REPO / "cases", into / "cases")
    (into / "platform" / "sandbox").mkdir(parents=True)
    shutil.copy(REPO / "platform" / "sandbox" / "declaration.yaml", into / "platform" / "sandbox" / "declaration.yaml")
    shutil.copytree(REPO / "deploy" / "kibana", into / "deploy" / "kibana")
    (into / RANGE_TEMPLATE).parent.mkdir(parents=True)
    shutil.copy(REPO / RANGE_TEMPLATE, into / RANGE_TEMPLATE)
    return into


def recorded(source: Path) -> None:
    probes = source / "wargames" / "w1" / "probes"
    probes.mkdir()
    cases = {**RECORDED, **{case: None for case in TOOL_RECORDED}}
    (probes / "manifest.json").write_text(json.dumps({
        "image": "ghcr.io/nekonic/cr-board", "recorded_at": "2026-11-20T00:00:00+00:00",
        "cases": {case: {"marker": f"probe-{case}"} for case in cases}}))
    for case, request in cases.items():
        (probes / f"{case}.pcap").write_bytes(b"\xd4\xc3\xb2\xa1" + case.encode())
        if request is not None:
            (probes / f"{case}.request.json").write_text(json.dumps(request))
            (probes / f"{case}.response.json").write_text(json.dumps({"status": 200, "body": "ok"}))


def with_second_sensor(source: Path) -> None:
    path = source / RANGE_TEMPLATE
    document = yaml.safe_load(path.read_text())
    document["devices"]["cr-ids2"] = dict(SECOND_SENSOR)
    document["watches"]["sensor2"] = "waf"
    path.write_text(yaml.safe_dump(document, sort_keys=False))


@pytest.fixture
def source(tmp_path, settings, monkeypatch):
    made = copied_source(tmp_path / "source")
    recorded(made)
    settings.CR_SOURCE = made
    monkeypatch.setattr("cr.config.SUBSTRATE", "testing.fakerange.connect")
    monkeypatch.setenv("CR_JUMP_DIR", str(tmp_path / "jump"))
    monkeypatch.setenv("CR_JUMP_HOST", "jump.range.test")
    return made


@pytest.fixture
def cyber_range():
    made = fakerange.DefenceRange()
    made.runner("sensor").rules = BASELINE
    made.node_runner("sensor").fires = {
        "board-sqli-search": {"1001": "SQL injection in search"},
        "board-normal-search-with-apostrophe": {"1001": "SQL injection in search"},
        "board-sqli-login-bypass": {"1002": "SQL login bypass"},
        "board-sqli-orderby-sqlmap": {"1001": "SQL injection in search"},
    }
    fakerange.HELD["range"] = made
    yield made
    fakerange.HELD.clear()


@pytest.fixture
def two_sensors(source, cyber_range):
    with_second_sensor(source)
    cyber_range.sensors["sensor2"] = Sensor(rules=BASELINE, path=SECOND_SENSOR["rules"])
    return cyber_range


@pytest.fixture
def board_round(db, source, cyber_range, learner):
    return rounds.opened(rounds.problem(objectives=["board-auth-user-admin"]), opened_by=learner)


@pytest.fixture
def defender(board_round, learner):
    return rounds.playing(board_round, "defence", user=learner)


@pytest.fixture
def as_defender(browser, defender, learner):
    browser.force_authenticate(learner)
    return browser


@pytest.fixture
def es():
    found = FakeElastic()
    with patch("telemetry.elastic.requests.post", found.post):
        yield found


@pytest.fixture
def at():
    return datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=5)


def rule_test(found, engine, given, player=None, cases=None) -> dict:
    from training.defence import rules
    return rules.tested(found, player, engine, given, rules.recordings(found, cases)).result
