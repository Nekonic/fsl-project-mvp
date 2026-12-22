import contextlib
import threading
import time

import pytest

from cr import errors
from cr.config import WafConfig
from sandbox.runner import Ran
from telemetry.models import Event
from tests.training.defence.conftest import BASELINE, DETECTION_ONLY, HTTP, LOGIN_RULE, SETUP, url
from training.defence import rules as service
from training.models import Mistake, RuleTest

SERVER = "/etc/nginx/defence/server.conf"
SEARCH_RULE = 'alert http any any -> any any (msg:"SQL injection in search"; sid:1001; rev:1;)\n'
LIMIT = "limit_req_zone $binary_remote_addr zone=ip:10m rate=5r/s;\n"
NO_LOGGING = 'alert http any any -> any any (msg:"quiet"; \\\nconfig: logging disable, type tx, scope tx; sid:1003;)\n'


def edited(cyber_range, engine, text, reloaded=True):
    if engine == "ids":
        cyber_range.sensors["sensor"].edited(text, reloaded)
    else:
        cyber_range.gateway.edited(HTTP, text, reloaded)


def live(cyber_range, engine):
    return cyber_range.sensors["sensor"].rules if engine == "ids" else cyber_range.gateway.files[HTTP]


def texts(client, found, engine):
    tail, path = ("ids/rules/versions/", "local.rules") if engine == "ids" else ("waf/versions/", HTTP)
    read = {}
    for listed in client.get(url(found, tail)).json():
        whole = client.get(url(found, f"{tail}{listed['version']}/")).json()
        files = {one["path"]: one["text"] for one in whole.pop("files")}
        assert whole == listed
        read[listed["version"], listed["source"]] = files[path]
    return read


@pytest.mark.parametrize("posture, rules, files", [
    (None, BASELINE, {}),
    ({"suricata_rules": SEARCH_RULE, "waf_files": {HTTP: LIMIT}}, SEARCH_RULE, {HTTP: LIMIT}),
    ({"waf_files": {SETUP: "SecRuleEngine On\n"}}, BASELINE, {SETUP: "SecRuleEngine On\n"}),
])
def test_a_round_starts_on_its_problem_s_settings_over_the_stock_ones_and_nothing_an_earlier_round_left(
        w1_round, cyber_range, posture, rules, files):
    gateway, sensor = cyber_range.gateway, cyber_range.sensors["sensor"]
    sensor.rules = LOGIN_RULE
    gateway.files.update({HTTP: "deny 192.0.2.1;\n", SERVER: "location / { deny all; }\n",
                          SETUP: "SecRuleEngine Off\n"})
    gateway.passed, gateway.asked = ["an earlier round's files"], "an earlier round's reload"
    w1_round.snapshot["start_posture"] = posture

    service.apply_posture(w1_round)

    whole = {**dict.fromkeys(WafConfig().files, ""), SETUP: gateway.stock_setup + DETECTION_ONLY, **files}
    assert (sensor.rules, sensor.loaded, gateway.files) == (rules, rules, whole)
    for engine, set_up in (("ids", {"local.rules": rules}), ("waf", whole)):
        assert [(one.version, one.source, one.files) for one in service.versions(w1_round, engine)] == [
            (1, "setup", set_up)]
    assert (gateway.passed, gateway.asked) == ([], None)


def test_a_start_file_nginx_refuses_is_rolled_back_and_refused_by_file_and_line(w1_round, cyber_range):
    before = dict(cyber_range.gateway.files)
    cyber_range.gateway.reload_fails = 'unknown directive "denyy"'
    w1_round.snapshot["start_posture"] = {"waf_files": {HTTP: "denyy all;\n"}}

    with pytest.raises(errors.EngineRefused) as refused:
        service.apply_posture(w1_round)

    assert [one.shown() for one in refused.value.errors] == [
        {"path": HTTP, "code": "crs_refused", "line": 2, "params": {"message": 'unknown directive "denyy"'}}]
    assert cyber_range.gateway.files == before and service.versions(w1_round, "waf") == []


@pytest.mark.parametrize("engine, start, first, second", [
    ("ids", BASELINE, SEARCH_RULE, f"# {NO_LOGGING.replace(chr(92) + chr(10), '')}{LOGIN_RULE}"),
    ("waf", "", "deny 203.0.113.9;\n", "allow all;\n")])
def test_each_reload_in_the_terminal_is_the_next_version_live_from_the_reload_and_read_back_by_its_number(
        as_defender, started, cyber_range, engine, start, first, second):
    box = cyber_range.sensors["sensor"] if engine == "ids" else cyber_range.gateway
    box.snapshot_at = time.time() - 120
    edited(cyber_range, engine, first)
    went_live = box.snapshot_at

    assert [service.record_terminal_reload(started), service.record_terminal_reload(started)] == [True, False]
    edited(cyber_range, engine, first)
    assert service.record_terminal_reload(started) is False
    edited(cyber_range, engine, second)
    assert service.record_terminal_reload(started) is True

    assert texts(as_defender, started, engine) == {(1, "setup"): start, (2, "terminal"): first, (3, "terminal"): second}
    made = service.versions(started, engine)[1]
    applied = Event.objects.filter(round_id=started.pk, kind="rule.applied", body__engine=engine, body__version=2).get()
    assert made.took_effect.timestamp() == pytest.approx(went_live, abs=0.001)
    assert (applied.body, applied.player_side) == (
        {"engine": engine, "version": 2, "source": "terminal", "live_at": made.took_effect.isoformat()}, "defence")
    assert not Mistake.objects.filter(round=started).exists()
    assert not RuleTest.objects.filter(round=started, engine="ids").exists()


@pytest.mark.parametrize("engine, reloaded, since", [("ids", BASELINE + SEARCH_RULE, BASELINE + LOGIN_RULE),
                                                     ("waf", "deny 203.0.113.9;\n", "allow all;\n")])
def test_an_edit_counts_once_it_is_reloaded_and_one_made_since_is_left_alone(started, cyber_range, engine, reloaded,
                                                                            since):
    edited(cyber_range, engine, reloaded, reloaded=False)
    assert service.record_terminal_reload(started) is False
    assert live(cyber_range, engine) == reloaded

    edited(cyber_range, engine, reloaded)
    edited(cyber_range, engine, since, reloaded=False)
    assert service.record_terminal_reload(started) is True

    newest = service.versions(started, engine)[-1]
    assert (newest.version, newest.files["local.rules" if engine == "ids" else HTTP]) == (2, reloaded)
    assert live(cyber_range, engine) == since


@pytest.mark.parametrize("engine, text, said", [
    ("ids", BASELINE + NO_LOGGING, "config: logging"),
    ("ids", BASELINE + "#" * 2_000_000 + "\n", "at most 2000000 bytes"),
    ("waf", "real_ip_header X-Forwarded-For;\n", "real_ip_header"),
], ids=["a rule that turns logging off", "a rule file over the cap", "a header read as the client"])
def test_a_reload_that_would_blind_the_platform_is_put_back_and_told_once(started, cyber_range, engine, text, said):
    before = live(cyber_range, engine)

    edited(cyber_range, engine, text)
    assert [service.record_terminal_reload(started), service.record_terminal_reload(started)] == [False, False]

    assert live(cyber_range, engine) == before
    assert [one.version for one in service.versions(started, engine)] == [1]
    refused = Event.objects.get(round_id=started.pk, kind="rule.refused")
    assert (refused.body["engine"], refused.body["version"], refused.player_side) == (engine, 1, "defence")
    assert said in refused.body["message"]


def test_a_box_the_platform_cannot_reach_records_nothing(started, cyber_range):
    def unreachable(argv, stdin=None, timeout=60.0):
        return Ran(255, "ssh: connect to host refused")

    cyber_range.gateway = cyber_range.nodes["sensor"] = unreachable

    assert service.record_terminal_reload(started) is False
    assert [len(service.versions(started, engine)) for engine in ("ids", "waf")] == [1, 1]


@pytest.mark.django_db(transaction=True)
def test_a_reload_two_readers_find_at_once_is_one_version(started, cyber_range, monkeypatch):
    both, reloaded, found = threading.Barrier(2), service.crs.reloaded, []

    def read_by_both(*given):
        snapshot = reloaded(*given)
        with contextlib.suppress(threading.BrokenBarrierError):
            both.wait(0.5)
        return snapshot

    monkeypatch.setattr(service.crs, "reloaded", read_by_both)
    edited(cyber_range, "waf", LIMIT)
    readers = [threading.Thread(target=lambda: found.append(service.record_waf_reload(started))) for _ in range(2)]
    for one in readers:
        one.start()
    for one in readers:
        one.join(10)

    assert [one.version for one in service.versions(started, "waf")] == [1, 2] and found.count(None) == 1
