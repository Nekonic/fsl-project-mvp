import base64
import json

import pytest

from cr.config import WafConfig
from sandbox import crs
from testing.fakes import LAID_CONFIG, FakeRunner, replayed_requests

WAF = WafConfig()
_, EXCLUSIONS, _, HTTP, SERVER = WAF.files
LAID = "/var/lib/cr-crstest/test-7"
FILES = {EXCLUSIONS: "SecRuleRemoveById 942100\n",
         SERVER: "location /accounts/login/ {\n    limit_req zone=login;\n    proxy_pass http://site:8000;\n}\n"}
PROBES = [
    {"marker": "board-sqli-union", "method": "GET", "path": "/search/?q=1%27+UNION+SELECT", "host": "w1.range"},
    {"marker": "board-normal-comment", "method": "POST", "path": "/posts/1/comment/", "host": "w1.range",
     "headers": {"Content-Type": "application/x-www-form-urlencoded", "Host": "evil"}, "body": "body=hi"},
]
AUDIT = "\n".join([
    *(json.dumps({"transaction": {"request": {"headers": {"X-Request-ID": marker}}, "messages": [
        {"message": "SQL Injection", "details": {"ruleId": "942100"}}]}}) for marker in ("board-sqli-union", "noise")),
    "not json"])


def waf(replayed="cr.probe 1 200\ncr.probe 0 403\n", live=None):
    listed = "\n".join(base64.b64encode((live or {}).get(path, "").encode()).decode() for path in WAF.files)
    return (FakeRunner().answer("head -c", listed).answer("replay.sh", replayed).answer("audit.log", AUDIT))


def left_alone(runner):
    return not [one for one in runner.sent if one.argv[4:5] and one.argv[4] in WAF.files
                and one.argv[2] != crs.READ_FILES or "nginx -s reload" in one.text]


def test_a_check_runs_nginx_t_on_a_copy_that_proxies_to_the_probe_stub_and_leaves_the_live_files_alone():
    runner = waf()

    assert crs.scratch_check(FILES, runner, WAF, 7) == []

    _, laid_out, exclusions, server, tested, removed = runner.sent
    for part in (f"cp -a {WAF.tree} {LAID}/modsecurity", f"cp -a {WAF.sites} {LAID}/sites",
                 f"SecAuditLog {LAID}/logs/audit.log", "proxy_pass http://127.0.0.1:19007;"):
        assert part in laid_out.argv[-1]
    assert (exclusions.argv[4], exclusions.stdin) == (EXCLUSIONS.replace(WAF.tree, f"{LAID}/modsecurity"), FILES[EXCLUSIONS])
    assert server.argv[4] == f"{LAID}/sites/server.conf"
    assert "proxy_pass http://127.0.0.1:19007;" in server.stdin and "site:8000" not in server.stdin
    assert tested.argv[-1].startswith(f"nginx -t -p {LAID} -c {LAID}/nginx.conf")
    assert f"rm -rf {LAID}" in removed.argv[-1] and left_alone(runner)


@pytest.mark.parametrize("scratch, test", [
    ("/etc/nginx/modsecurity", 7), ("/etc/nginx/modsecurity/crs/rules", 7), ("/etc/nginx/defence/scratch", 7),
    (WAF.scratch, 0)])
def test_a_scratch_on_or_around_the_live_files_or_without_a_test_s_own_number_is_refused(scratch, test):
    with pytest.raises(ValueError):
        crs.scratch_for(WafConfig(scratch=scratch), test)


@pytest.mark.parametrize("files, live, file, line", [
    ({"/etc/nginx/nginx.conf": ""}, {}, "/etc/nginx/nginx.conf", None),
    (FILES, {HTTP: "deny all;\naccess_log /etc/cron.d/x;\n"}, HTTP, 2)])
def test_files_the_check_refuses_and_a_live_file_a_terminal_made_so_are_never_loaded_in_a_scratch(files, live, file, line):
    runner = waf(live=live)

    assert [(one["file"], one["line"]) for one in crs.scratch_check(files, runner, WAF, 7)] == [(file, line)]
    assert [one for one in runner.sent if one.argv[2] != crs.READ_FILES] == []


def test_each_probe_is_replayed_to_the_scratch_alone_and_answered_with_its_own_alerts():
    runner = waf()

    assert crs.scratch_test(FILES, runner, WAF, 7, PROBES) == {
        "board-sqli-union": {"status": 403, "refused": True, "alerts": [{"rule": "942100", "signature": "SQL Injection"}]},
        "board-normal-comment": {"status": 200, "refused": False, "alerts": []}}

    [replay] = runner.matching("replay.sh")
    assert replayed_requests(replay.stdin) == [
        ("board-sqli-union", "http://127.0.0.1:18007/search/?q=1%27+UNION+SELECT"),
        ("board-normal-comment", "http://127.0.0.1:18007/posts/1/comment/")]
    configs = base64.b64decode(LAID_CONFIG.search(replay.stdin)[1]).decode().split("\nnext\n")
    assert all('header = "Host: w1.range"' in one and "evil" not in one for one in configs)
    assert f"printf %s Ym9keT1oaQ== | base64 -d > {LAID}/bodies/1" in replay.stdin
    assert replay.timeout >= crs.PROBE_TIMEOUT * len(PROBES)
    [started] = runner.matching("probe-upstream.py")
    assert "--port 19007" in started.text and json.loads(started.stdin) == PROBES
    assert started.text.index(f"nginx -p {LAID}") < started.text.index("until curl -s -o /dev/null http://127.0.0.1:19007/")
    assert "-s stop" in runner.sent[-1].text and f"rm -rf {LAID}" in runner.sent[-1].text and left_alone(runner)


@pytest.mark.parametrize("answered, status, refused", [
    ("cr.probe 0 403 ", 403, True), ("cr.probe 0 403 200", 403, True), ("cr.probe 0 400 ", 400, True),
    ("cr.probe 0 403 403", 403, False), ("cr.probe 0 502 ", 502, False), ("curl: (28) timeout", 0, False)])
def test_a_probe_is_refused_only_when_the_waf_and_not_the_site_answered_so(answered, status, refused):
    found = crs.scratch_test(FILES, waf(f"{answered}\ncr.probe 1 200 200\n"), WAF, 7, PROBES)

    assert [(one["status"], one["refused"]) for one in found.values()] == [(status, refused), (200, False)]


@pytest.mark.parametrize("failing, said, file, line", [
    ("nginx -t -p", f'nginx: [emerg] unknown directive "limit_reqq" in {LAID}/sites/server.conf:2', SERVER, 2),
    ("probe-upstream.py", "nginx: [emerg] bind() to 127.0.0.1:18007 failed", "files", None),
    ("cp -a", "cp: cannot create directory: No space left on device", "files", None)])
def test_a_scratch_that_does_not_stand_is_told_replays_nothing_and_is_cleaned_up(failing, said, file, line):
    runner = waf().answer(failing, said, 1)

    with pytest.raises(crs.WafRefused) as refused:
        crs.scratch_test(FILES, runner, WAF, 7, PROBES)

    [error] = refused.value.errors
    assert (error.path, error.line) == (file, line) and "/sites" not in error.params["message"]
    assert not runner.matching("replay.sh") and f"rm -rf {LAID}" in runner.sent[-1].text
