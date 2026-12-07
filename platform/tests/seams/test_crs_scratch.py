import base64
import json

import pytest

from cr.config import WafConfig
from sandbox import crs
from testing.fakes import LAID_CONFIG, FakeRunner, replayed_requests

WAF = WafConfig(reload="nginx -t 2>&1 && nginx -s reload 2>&1", pid="/run/nginx.pid")
EXCLUSIONS = "/etc/nginx/modsecurity/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf"
BOARD = "/etc/nginx/defence/server.conf"
FILES = {EXCLUSIONS: 'SecRule REQUEST_FILENAME "@beginsWith /search/" '
                     '"id:10001,phase:1,pass,nolog,ctl:ruleRemoveTargetById=942100;ARGS:q"\n',
         BOARD: "location /accounts/login/ {\n    limit_req zone=login;\n    proxy_pass http://board:8000;\n}\n"}
PROBES = [
    {"marker": "board-sqli-union", "method": "GET", "path": "/search/?q=1%27+UNION+SELECT", "host": "board.range.fsl.aps.or.kr"},
    {"marker": "board-normal-comment", "method": "POST", "path": "/posts/1/comment/", "host": "board.range.fsl.aps.or.kr",
     "headers": {"Content-Type": "application/x-www-form-urlencoded", "Host": "evil"}, "body": "body=hi"},
]
AUDIT = "\n".join(json.dumps(record) for record in [
    {"transaction": {"request": {"headers": {"X-Request-ID": "board-sqli-union"}},
                     "messages": [{"message": "SQL Injection Attack Detected via libinjection",
                                   "details": {"ruleId": "942100"}},
                                  {"message": "Inbound Anomaly Score Exceeded", "details": {"ruleId": "949110"}}]}},
    {"transaction": {"request": {"headers": {"x-request-id": "noise"}}, "messages": []}},
]) + "\nnot json\n"


def configs(script: str) -> list[str]:
    return base64.b64decode(LAID_CONFIG.search(script)[1]).decode().split("\nnext\n")


LIVE_FILES = "iflag=nofollow,nonblock status=none 2>/dev/null | base64 -w0"
EMPTY_LIVE = "\n" * len(WAF.files)


def gateway():
    return (FakeRunner()
            .answer(LIVE_FILES, EMPTY_LIVE)
            .answer("nginx -t -p", "nginx: configuration file test is successful")
            .answer("replay.sh", "cr.probe 1 200\ncr.probe 0 403\n")
            .answer("audit.log", AUDIT))


def test_the_scratch_lives_apart_from_the_live_crs_tree_and_its_port_is_named_by_the_test():
    scratch = crs.scratch_for(WAF, 7)

    assert scratch.prefix == "/var/lib/cr-crstest/test-7"
    assert (scratch.port, scratch.upstream_port) == (18007, 19007)
    assert WAF.tree == "/etc/nginx/modsecurity"


@pytest.mark.parametrize("scratch", ["/etc/nginx/modsecurity", "/etc/nginx/modsecurity/crs/rules",
                                     "/etc/nginx/defence/scratch"])
def test_a_scratch_on_or_around_the_live_files_is_refused(scratch):
    with pytest.raises(ValueError):
        crs.scratch_for(WafConfig(scratch=scratch), 7)


def test_a_test_id_must_be_a_positive_number():
    with pytest.raises(ValueError):
        crs.scratch_for(WAF, 0)


def test_the_scratch_check_runs_nginx_t_on_its_own_prefix_and_never_writes_or_reloads_the_live_files():
    waf = gateway()

    assert crs.scratch_check(FILES, waf, WAF, 7) == []

    read_live, laid_out, exclusions, board, tested, removed = waf.sent
    assert read_live.argv[2] == crs.READ_FILES
    script = laid_out.argv[-1]
    assert "cp -a /etc/nginx/modsecurity /var/lib/cr-crstest/test-7/modsecurity" in script
    assert "cp -a /etc/nginx/defence /var/lib/cr-crstest/test-7/sites" in script
    assert "SecAuditLog /var/lib/cr-crstest/test-7/logs/audit.log" in script
    assert "proxy_pass http://127.0.0.1:19007;" in script, "the copied site files proxy to the probe stub, not the target"
    assert exclusions.argv[4] == ("/var/lib/cr-crstest/test-7/modsecurity/crs/rules/"
                                  "REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf") and exclusions.stdin == FILES[EXCLUSIONS]
    assert board.argv[4] == "/var/lib/cr-crstest/test-7/sites/server.conf"
    assert "proxy_pass http://127.0.0.1:19007;" in board.stdin and "board:8000" not in board.stdin
    assert tested.argv[-1].startswith("nginx -t -p /var/lib/cr-crstest/test-7 -c /var/lib/cr-crstest/test-7/nginx.conf")
    assert "rm -rf /var/lib/cr-crstest/test-7" in removed.argv[-1]
    assert not any(one.argv[4:5] in ([EXCLUSIONS], [BOARD]) or "nginx -s reload" in one.text for one in waf.sent)


def test_nginx_errors_come_back_with_the_live_file_and_line():
    waf = FakeRunner().answer(LIVE_FILES, EMPTY_LIVE).answer("nginx -t -p", (
        "nginx: [emerg] unknown directive \"limit_reqq\" in /var/lib/cr-crstest/test-7/sites/server.conf:2\n"
        "nginx: configuration file /var/lib/cr-crstest/test-7/nginx.conf test failed\n"), 1)

    assert crs.scratch_check(FILES, waf, WAF, 7) == [
        {"file": BOARD, "line": 2, "message": 'unknown directive "limit_reqq"'}]
    assert "rm -rf /var/lib/cr-crstest/test-7" in waf.sent[-1].text


def test_files_the_check_refuses_never_reach_the_waf():
    waf = FakeRunner()

    assert crs.scratch_check({"/etc/nginx/nginx.conf": ""}, waf, WAF, 7)[0]["file"] == "/etc/nginx/nginx.conf"
    assert waf.sent == []


def test_a_live_file_carrying_the_platform_s_logging_is_refused_before_the_scratch_loads_it():
    live = "\n".join("YWNjZXNzX2xvZyAvZXRjL2Nyb24uZC94Owo=" if path == WafConfig().files[3] else ""
                     for path in WAF.files)
    waf = FakeRunner().answer(LIVE_FILES, live)

    found = crs.scratch_check(FILES, waf, WAF, 7)

    assert [(one["file"], one["line"]) for one in found] == [("/etc/nginx/defence/http.conf", 1)]
    assert [one.argv[2] for one in waf.sent] == [crs.READ_FILES]


def test_the_scratch_test_replays_each_probe_to_loopback_and_reads_its_own_audit_log():
    waf = gateway()

    found = crs.scratch_test(FILES, waf, WAF, 7, PROBES)

    assert found == {
        "board-sqli-union": {"status": 403, "refused": True, "denied": False, "alerts": [
            {"rule": "942100", "signature": "SQL Injection Attack Detected via libinjection"},
            {"rule": "949110", "signature": "Inbound Anomaly Score Exceeded"}]},
        "board-normal-comment": {"status": 200, "refused": False, "denied": False, "alerts": []},
    }
    [replay] = waf.matching("replay.sh")
    assert replayed_requests(replay.stdin) == [
        ("board-sqli-union", "http://127.0.0.1:18007/search/?q=1%27+UNION+SELECT"),
        ("board-normal-comment", "http://127.0.0.1:18007/posts/1/comment/")]
    assert 'header = "Host: board.range.fsl.aps.or.kr"' in configs(replay.stdin)[0]
    assert 'header = "Host: evil"' not in configs(replay.stdin)[1]
    assert "printf %s Ym9keT1oaQ== | base64 -d > /var/lib/cr-crstest/test-7/bodies/1" in replay.stdin
    assert not any(one.argv[0] == "curl" for one in waf.sent)
    started = next(one for one in waf.sent if "probe-upstream.py" in one.text)
    assert "--port 19007" in started.text and json.loads(started.stdin) == PROBES
    assert "nginx -p /var/lib/cr-crstest/test-7 -c /var/lib/cr-crstest/test-7/nginx.conf" in started.text
    stopped = waf.sent[-1].text
    assert "-s stop" in stopped and "rm -rf /var/lib/cr-crstest/test-7" in stopped
    assert not any("nginx -s reload" in one.text or one.argv[4:5] == [EXCLUSIONS] for one in waf.sent)


def test_a_scratch_config_nginx_refuses_is_a_refusal_with_field_errors_and_still_cleans_up():
    waf = FakeRunner().answer("nginx -t -p", "nginx: [emerg] bad in /x.conf:4", 1)

    with pytest.raises(crs.WafRefused) as refused:
        crs.scratch_test(FILES, waf, WAF, 7, PROBES)

    assert [error.shown() for error in refused.value.errors] == [
        {"path": "/x.conf", "code": "crs_refused", "line": 4, "params": {"message": "bad"}}]
    assert not waf.matching("replay.sh")
    assert "rm -rf /var/lib/cr-crstest/test-7" in waf.sent[-1].text


def test_every_probe_is_replayed_in_one_call_and_a_probe_with_no_answer_reads_status_0():
    waf = FakeRunner().answer(LIVE_FILES, EMPTY_LIVE).answer("replay.sh", "cr.probe 1 403\ncurl: (28) timeout\n")

    found = crs.scratch_test(FILES, waf, WAF, 7, PROBES)

    assert {marker: answer["status"] for marker, answer in found.items()} == {
        "board-sqli-union": 0, "board-normal-comment": 403}
    assert len(waf.matching("replay.sh")) == 1
    assert waf.matching("replay.sh")[0].timeout >= crs.PROBE_TIMEOUT * len(PROBES)


def test_the_replay_waits_until_the_stub_upstream_answers():
    waf = gateway()

    crs.scratch_test(FILES, waf, WAF, 7, PROBES)

    started = next(one for one in waf.sent if "probe-upstream.py" in one.text).text
    assert started.index("nginx -p") < started.index("until curl -s -o /dev/null http://127.0.0.1:19007/")
    assert started.index("probe-upstream.py") < started.index("until curl")


def test_no_probes_send_no_replay():
    waf = gateway()

    assert crs.scratch_test(FILES, waf, WAF, 7, []) == {}
    assert not waf.matching("replay.sh")


def replayed_as(output: str) -> FakeRunner:
    return (FakeRunner().answer(LIVE_FILES, EMPTY_LIVE)
            .answer("nginx -t -p", "nginx: configuration file test is successful")
            .answer("replay.sh", output)
            .answer("audit.log", AUDIT))


def test_a_403_the_recorded_upstream_answered_is_the_site_s_own_answer_and_no_refusal():
    found = crs.scratch_test(FILES, replayed_as("cr.probe 0 403 403\ncr.probe 1 403 \n"), WAF, 7, PROBES)

    assert {marker: (answer["status"], answer["refused"]) for marker, answer in found.items()} == {
        "board-sqli-union": (403, False), "board-normal-comment": (403, True)}


def test_a_bad_gateway_is_no_refusal_and_a_403_over_the_upstream_s_200_is_the_waf_s():
    found = crs.scratch_test(FILES, replayed_as("cr.probe 0 502 \ncr.probe 1 403 200\n"), WAF, 7, PROBES)

    assert [answer["refused"] for answer in found.values()] == [False, True]
