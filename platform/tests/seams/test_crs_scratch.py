import base64

import pytest

from cr.config import WafConfig
from sandbox import crs
from testing.fakes import FakeRunner

WAF = WafConfig()
_, EXCLUSIONS, _, HTTP, SERVER = WAF.files
LAID = "/var/lib/cr-crstest/test-7"
FILES = {EXCLUSIONS: "SecRuleRemoveById 942100\n",
         SERVER: "location /accounts/login/ {\n    limit_req zone=login;\n    proxy_pass http://site:8000;\n}\n"}
PROBES = [{"marker": "board-sqli-union", "path": "/search/?q=1%27+UNION+SELECT"},
          {"marker": "board-normal-comment", "path": "/"}]


def waf(answers="", live=None, heard=""):
    listed = "\n".join(base64.b64encode((live or {}).get(path, "").encode()).decode() for path in WAF.files)
    return (FakeRunner().answer("head -c", listed).answer("replay.sh", heard)
            .answer("answers.log", answers).answer("audit.log", "a line cut short"))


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


@pytest.mark.parametrize("answered, heard, status, refused", [
    ("403|||", "403 0", 403, True), ("403|200||", "403 0", 403, True), ("400|||", "400 0", 400, True),
    ("403|403||", "403 0", 403, False), ("502|502||", "502 0", 502, False), ("499|||", "499 0", 499, True),
    ("499|||", "000 52", 499, True), ("499|||", "000 28", 499, False), ("499|-|DELAYED|", "000 28", 499, False),
    ("cut short", "403 0", 403, True), ("cut short", "200 0", 200, False), ("cut short", "000 7", 0, False)])
def test_a_probe_is_refused_only_when_the_waf_and_not_the_site_answered_so(answered, heard, status, refused):
    found = crs.scratch_test(FILES, waf(f"40002|{answered}\n40004|200|200||\n",
                                        heard=f"0 40002 {heard}\n1 40004 200 0\n"), WAF, 7, PROBES)

    assert [(one["status"], one["refused"]) for one in found.values()] == [(status, refused), (200, False)]


@pytest.mark.parametrize("failing, said, file, line", [
    ("nginx -t -p", f'nginx: [emerg] unknown directive "limit_reqq" in {LAID}/sites/server.conf:2', SERVER, 2),
    ("cp -a", "cp: cannot create directory: No space left on device", "files", None)])
def test_a_scratch_that_does_not_stand_is_told_replays_nothing_and_is_cleaned_up(failing, said, file, line):
    runner = waf().answer(failing, said, 1)

    with pytest.raises(crs.WafRefused) as refused:
        crs.scratch_test(FILES, runner, WAF, 7, PROBES)

    [error] = refused.value.errors
    assert (error.path, error.line) == (file, line) and "/sites" not in error.params["message"]
    assert not runner.matching("replay.sh") and f"rm -rf {LAID}" in runner.sent[-1].text
    assert "cp -a" not in runner.sent[-1].text, "the layout clears what stood there before; the last word is a clean-up"
