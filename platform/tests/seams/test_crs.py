import pathlib
import subprocess
import time

import pytest

from cr import config
from sandbox import crs
from sandbox.runner import Ran
from testing.fakes import Gateway

WAF = config.WafConfig()
RELOAD = ["sh", "-c", WAF.reload]
SETUP, EXCLUSIONS, AFTER, HTTP, SERVER = WAF.files
EMPTY = {path: "" for path in WAF.files}


def written(gateway) -> list[str]:
    return [one.argv[4] for one in gateway.sent if one.argv[:3] == ["sh", "-c", crs.WRITE_FILE]]


def test_the_waf_files_are_read_whole_and_the_stock_ones_are_the_shipped_crs_setup_and_nothing_else():
    held = {**EMPTY, HTTP: "limit_req_zone $binary_remote_addr zone=ip:10m rate=5r/s;\n", EXCLUSIONS: "한 줄\n"}
    gateway = Gateway(files=dict(held), stock_setup='SecAction "id:900990,phase:1,pass,nolog"\n')

    assert crs.read(gateway, WAF) == held
    assert crs.stock(gateway, WAF) == {**EMPTY, SETUP: 'SecAction "id:900990,phase:1,pass,nolog"\n'}
    for reading in (crs.read, crs.stock):
        with pytest.raises(crs.WafUnreadable):
            reading(lambda argv, stdin=None, timeout=60.0: Ran(255, "ssh: connect refused"), WAF)


def test_a_change_writes_only_the_changed_files_then_reloads_nginx():
    gateway = Gateway(files={**EMPTY, SETUP: "SecRuleEngine On\n"})

    merged = crs.apply({EXCLUSIONS: "SecRuleRemoveById 942100\n", HTTP: ""}, gateway, WAF)

    assert merged == gateway.files == {**EMPTY, SETUP: "SecRuleEngine On\n", EXCLUSIONS: "SecRuleRemoveById 942100\n"}
    assert written(gateway) == [EXCLUSIONS]
    sent = [one.argv for one in gateway.sent]
    assert sent.count(RELOAD) == 1 and sent.index(RELOAD) > sent.index(["sh", "-c", crs.WRITE_FILE, "sh", EXCLUSIONS])
    assert WAF.reload.index("nginx -t") < WAF.reload.index("&& nginx -s reload"), "nginx here has no systemd"


def test_files_nginx_refuses_are_rolled_back_and_told_with_the_file_and_line():
    gateway = Gateway(files={**EMPTY, HTTP: "deny 203.0.113.9;\n"}, reload_fails='unknown directive "x"')

    with pytest.raises(crs.WafRefused) as refused:
        crs.apply({HTTP: "x;\n"}, gateway, WAF)

    assert gateway.files[HTTP] == "deny 203.0.113.9;\n"
    assert [error.shown() for error in refused.value.errors] == [
        {"path": HTTP, "code": "crs_refused", "line": 2, "params": {"message": 'unknown directive "x"'}}]


@pytest.mark.parametrize("path, text, line", [
    ("/etc/nginx/nginx.conf", "", None), (EXCLUSIONS, 7, None), (SETUP, "#" * (crs.MOST_BYTES + 1), None),
    (HTTP, "deny all;\naccess_log off;\n", 2), (SERVER, "  log_format mine '$remote_addr';\n", 1),
    (SERVER, "error_log /dev/null;\n", 1), (HTTP, "set_real_ip_from 127.0.0.1;\n", 1),
    (HTTP, "deny all; real_ip_header X-Forwarded-For;\n", 1), (SERVER, "real_ip_recursive on;\n", 1),
    (SERVER, "location / { access_log off; proxy_pass http://10.30.128.59; }\n", 1),
    (HTTP, "http { include x; }\n", 1), (SERVER, "'modsecurity_rules_file' /tmp/x.conf;\n", 1),
    (SERVER, 'add_header X-A "#";\n"error_log" /dev/null;\n', 2),
    (SERVER, "add_header X-A 'a;b'; 'log_format' x '$x';\n", 1),
    (SERVER, 'default_type ${{"x;\naccess_log off;\n#"\n', 2), (SERVER, 'add_header X a\\ "x;\naccess_log off;\n# "\n', 2),
    (SETUP, "SecAuditEngine Off\n", 1), (SETUP, "SecRuleEngine On\rInclude /tmp/x.conf\n", 1),
    (EXCLUSIONS, "  IncludeOptional /tmp/x.conf\n", 1), (SERVER, "modsecurity_rules 'SecAuditLog /tmp/x';\n", 1),
    (SERVER, '"modsecurity_rules" "SecRuleEngine On\\n  Include /tmp/x.conf";\n', 1),
    (AFTER, 'SecRule ARGS "@rx #" "id:1,phase:1,pass,ctl:auditEngine=Off"\n', 1),
    (AFTER, 'SecRule ARGS "@rx x" "id:1,phase:1,pass,\\\n#ctl:auditEngine=Off"\n', 2),
])
def test_a_text_that_would_change_the_platform_s_measurement_never_reaches_the_waf(path, text, line):
    gateway = Gateway()

    with pytest.raises(crs.WafRefused) as refused:
        crs.apply({path: text}, gateway, WAF)

    assert [(error.path, error.line) for error in refused.value.errors] == [(path, line)]
    assert gateway.sent == []


@pytest.mark.parametrize("text", [
    "SecRuleEngine Off\n", 'SecAction "id:900000,phase:1,pass,setvar:tx.blocking_paranoia_level=3"\n',
    "deny 203.0.113.9; # access_log stays as the platform set it\n", 'add_header X-A "include";\n',
    '"add_header" X-A access_log;\n', "default_type x}include;\n", '#SecAction \\\n#  "id:1,ctl:auditEngine=Off"\n',
    'modsecurity_rules "a\\\\nInclude /tmp/x.conf";\n'])
def test_what_is_the_defence_s_to_set_or_only_looks_like_a_guarded_directive_is_accepted(text):
    assert crs.refusals({SERVER: text}, WAF) == []


def test_a_guarded_directive_a_terminal_left_in_a_live_file_is_refused_before_a_console_change_would_load_it():
    gateway = Gateway(files={**EMPTY, HTTP: "access_log /etc/cron.d/x;\n"})

    with pytest.raises(crs.WafRefused) as refused:
        crs.apply({SERVER: "deny 203.0.113.9;\n"}, gateway, WAF)

    assert [(error.path, error.line) for error in refused.value.errors] == [(HTTP, 1)]
    assert written(gateway) == [] and RELOAD not in [one.argv for one in gateway.sent]


class Workers(Gateway):
    def __init__(self, workers, **given):
        super().__init__(**given)
        self.listed = list(workers)

    def __call__(self, argv, stdin=None, timeout=60.0):
        if argv[-1] == crs.workers_of(WAF.pid):
            return Ran(0, self.listed.pop(0) if len(self.listed) > 1 else self.listed[0])
        return super().__call__(argv, stdin, timeout)


def test_a_change_is_live_once_a_new_nginx_worker_serves_and_rolled_back_when_none_starts(monkeypatch):
    monkeypatch.setattr(crs.time, "sleep", lambda seconds: None)
    settled = Workers(["11 12", "11 12", "11 12 21 22", "still waiting"])
    crs.apply({HTTP: "deny 203.0.113.9;\n"}, settled, WAF)
    assert settled.listed == ["still waiting"] and written(settled) == [HTTP], "old worker 11 is still draining"

    stuck = Workers(["11 12"], files={**EMPTY, HTTP: "the previous file\n"})
    with pytest.raises(crs.WafRefused, match="no worker"):
        crs.apply({HTTP: "deny all;\n"}, stuck, WAF)
    assert stuck.files[HTTP] == "the previous file\n"
    assert [one.argv for one in stuck.sent if one.argv[2] != crs.REVOKE][-1] == RELOAD
    assert stuck.passed == [], "the platform's own reload leaves no hash a terminal reload could use"


def local(argv, stdin=None, timeout=60.0) -> Ran:
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
    return Ran(done.returncode, done.stdout + done.stderr)


@pytest.fixture
def disk(tmp_path):
    tree, sites = tmp_path / "modsecurity", tmp_path / "defence"
    (tree / "crs" / "rules").mkdir(parents=True)
    sites.mkdir()
    return config.WafConfig(
        files=(str(tree / "crs" / "crs-setup.conf"), str(tree / "crs" / "rules" / "REQUEST-900.conf"),
               str(sites / "http.conf"), str(sites / "missing" / "server.conf")),
        tree=str(tree), sites=str(sites), reload="true", pid=str(tmp_path / "nginx.pid"),
        passed=str(tmp_path / "waf.passed"), snapshot=str(tmp_path / "reloaded"))


def test_a_write_that_fails_part_way_puts_back_the_files_already_written(disk):
    setup, server = pathlib.Path(disk.files[0]), disk.files[-1]
    setup.write_text("SecRuleEngine DetectionOnly\n")

    with pytest.raises(crs.WafRefused, match="could not write .*server.conf"):
        crs.apply({str(setup): "SecRuleEngine On\n", server: "deny 203.0.113.9;\n"}, local, disk)

    assert setup.read_text() == "SecRuleEngine DetectionOnly\n"


def test_a_terminal_s_file_of_the_most_characters_is_read_whole_and_a_longer_one_only_as_far_as_its_refusal_needs(disk):
    setup, *others = (pathlib.Path(f"{disk.snapshot}{path}") for path in disk.files)
    for laid in (setup, *others):
        laid.parent.mkdir(parents=True, exist_ok=True)
        laid.write_text("")
    pathlib.Path(disk.snapshot, "at").write_text("1800000000.5\n")

    whole = "\U0001F600" * crs.MOST_BYTES
    setup.write_text(whole)
    found = crs.reloaded(local, disk)
    assert (found.at, found.files[disk.files[0]]) == (1800000000.5, whole) and crs.refusals(found.files, disk) == []

    for path in (setup, pathlib.Path(disk.files[0])):
        path.write_bytes(b"#" * (30 * 1024 * 1024))
    for files in (crs.reloaded(local, disk).files, crs.read(local, disk)):
        assert len(files[disk.files[0]]) <= 4 * crs.MOST_BYTES + 1
        assert crs.too_large(files, disk) == ["too_large", f"most {crs.MOST_BYTES}", f"file {disk.files[0]}"]

    others[0].unlink()
    assert crs.reloaded(local, disk) is None, "a snapshot missing a file is no snapshot"


@pytest.mark.parametrize("said, file, line, message", [
    ('nginx: [emerg] "modsecurity_rules_file" directive Rules error. File: /s/test-7/modsecurity/crs/crs-setup.conf. '
     "Line: 4. Column: 9. Invalid input: SecRuleEngin On in /s/test-7/nginx.conf:21", SETUP, 4,
     f'"modsecurity_rules_file" directive Rules error. File: {SETUP}. Line: 4. Column: 9. Invalid input: SecRuleEngin On'),
    ('2026/12/04 20:49:51 [emerg] 7784#7784: unknown directive "denyy" in /s/test-7/sites/http.conf:2', HTTP, 2,
     'unknown directive "denyy"'),
    ("2026/12/04 20:49:52 [error] 7784#7784: *12 access forbidden by rule", None, None, "access forbidden by rule"),
    ('nginx: [emerg] "modsecurity_rules_file" directive Rules error. File: /s/test-7/modsecurity/crs/rules/'
     "REQUEST-901-INITIALIZATION.conf. Line: 1. Column: 7. Expecting an action, got: # ---- in /s/test-7/nginx.conf:21",
     EXCLUSIONS, 2, '"modsecurity_rules_file" directive Rules error. File: /etc/nginx/modsecurity/crs/rules/'
     "REQUEST-901-INITIALIZATION.conf. Line: 1. Column: 7. Expecting an action, got: # ----"),
], ids=["a rule", "a directive", "no file", "an unfinished chain is the shown file's last line"])
def test_an_nginx_error_names_the_learner_s_own_file_and_line(said, file, line, message):
    edited = {EXCLUSIONS: 'SecRule ARGS "@rx a" "id:1,phase:2,deny,chain"\nSecRule ARGS "@rx b"\n'}

    printed = f"{said}\nnginx: configuration file /s/test-7/nginx.conf test failed\n"

    assert crs.nginx_errors(printed, {"/s/test-7/modsecurity": WAF.tree, "/s/test-7/sites": WAF.sites}, WAF, edited) == [
        {"file": file, "line": line, "message": message}]


ZONE = "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n"
SLOW = "limit_req_zone $binary_remote_addr zone=slow:1m rate=1r/m;\n"


def zoned(*parameters):
    return f"limit_req_zone $binary_remote_addr {' '.join(parameters)};\n"


@pytest.mark.parametrize("http, server, limits", [
    (ZONE, "limit_req zone=perip burst=4 nodelay;\n", [("perip", 120, 4)]),
    (f"#{ZONE}", "location /login/ {\n    limit_req zone=perip;\n}\n", [("perip", None, 0)]),
    (ZONE, "# limit_req zone=perip;\n", []),
    (zoned("rate=30r/m", "zone=slow:1m"), "limit_req zone=slow;\n", [("slow", 30, 0)]),
    (zoned('"zone=quoted:10m"', '"rate=1"'), "'limit_req' \"zone=quoted\" 'burst=2';\n", [("quoted", 60, 2)]),
    (f'"limit_req_zone" {ZONE.partition(" ")[2]}', 'location / {\n    "limit_req" zone=perip;\n}\n', [("perip", 120, 0)]),
    (zoned("zone=a=b:10m", "rate=00001r/m"), "limit_req zone=a=b;\n", [("a=b", 1, 0)]),
    (zoned("zone=nosize", "rate=1r/s"), "limit_req zone=nosize;\n", [("nosize", None, 0)]),
    (zoned("zone=first:1m", "zone=last:1m"), "limit_req zone=first;\nlimit_req zone=last;\n",
     [("first", None, 0), ("last", 60, 0)]),
    (ZONE + SLOW, "limit_req zone=slow zone=perip burst=10 burst=1;\n", [("perip", 120, 1)]),
    (ZONE, f"limit_req zone=perip burst={'9' * 5_000};\n", [("perip", 120, 0)]),
    (f'add_header X "#"; {SLOW}', "add_header X 'it\\'s'; limit_req zone=slow # burst=9\n burst=5;\n", [("slow", 1, 5)]),
    (SLOW, 'add_header X "a; limit_req zone=slow";\n"limit\\_req" zone=slow;\n', []),
])
def test_a_rate_limit_is_read_as_nginx_applies_it(http, server, limits):
    assert [(one.zone, one.rate_rpm, one.burst) for one in crs.limits_in({HTTP: http, SERVER: server})] == limits


@pytest.mark.parametrize("rate, burst, below", [
    ("rate=90r/m", 4, False), ("rate=2r/s", 4, False), ("rate=89r/m", 20, True), ("rate=1", 20, True),
    ("rate=90r/m", 3, True), *((rate, 20, True) for rate in (
        "rate=0", "rate=abc", "rate=1r/h", "rate=-1r/s", "rate=1.5r/s", "rate=18446744073709552r/s",
        "rate=9223372036854776", "rate=" + "9" * 5_000))], ids=lambda given: str(given)[:24])
def test_a_limit_under_the_floor_by_its_rate_or_burst_or_at_a_rate_nobody_can_read_is_told(rate, burst, below):
    files = {HTTP: zoned("zone=perip:10m", rate) + SLOW, SERVER: f"limit_req zone=perip burst={burst};\n"}

    assert [one.zone for one in crs.limits_below(files, 90, 4)] == (["perip"] if below else []), (
        "nginx:1.27 takes rate=18446744073709552r/s and throttles as 1r/s or slower; an unused zone refuses nothing")


DETECT, REFUSE = {SETUP: "SecRuleEngine DetectionOnly\n"}, {SETUP: "SecRuleEngine On\n"}
MATCHED = 'SecRule REMOTE_ADDR "@ipMatch 198.51.100.7,73.0.0.12" "id:1001,phase:1,deny"\n'
ADMIN_PAGE = '    SecRule REQUEST_URI "@beginsWith /admin/" "t:none"\n'
ENGINE_BY_RULE = 'SecAction "id:1000,phase:1,pass,ctl:ruleEngine=On"\n'


@pytest.mark.parametrize("files, by_nginx, by_either", [
    ({SERVER: "allow 73.0.0.11;\ndeny all;\n"}, ["73.0.0.12"], ["73.0.0.12"]),
    ({**DETECT, HTTP: "deny 73.0.0.0/24;\n"}, ["73.0.0.11", "73.0.0.12"], ["73.0.0.11", "73.0.0.12"]),
    ({SERVER: "location /wp-admin/ {\n    deny all;\n}\n"}, [], []),
    ({SERVER: "location / {\n    limit_except GET POST {\n        deny all;\n    }\n}\n"}, [], []),
    ({SERVER: "location / {\n    deny 73.0.0.11;\n}\n"}, ["73.0.0.11"], ["73.0.0.11"]),
    ({HTTP: "# deny 73.0.0.0/24;\ndeny 5.188.10.10;\ndeny unix:;\ndeny 73.0.0.300;\n"}, [], []),
    ({SERVER: 'deny "73.0.0.11";\n\'deny\' \'73.0.0.12\';\n'}, ["73.0.0.11", "73.0.0.12"], ["73.0.0.11", "73.0.0.12"]),
    ({SERVER: 'add_header X "a # b"; deny 73.0.0.11;\n'}, ["73.0.0.11"], ["73.0.0.11"]),
    ({SERVER: 'add_header X "a; deny 73.0.0.11; }";\ndeny # 73.0.0.12;\n 73.0.0.12;\n'}, ["73.0.0.12"], ["73.0.0.12"]),
    ({SERVER: 'location ~ "^/a{2}/" {\n    deny "all";\n}\nallow "73.0.0.11";\ndeny "all";\n'}, ["73.0.0.12"], ["73.0.0.12"]),
    ({**REFUSE, EXCLUSIONS: MATCHED}, [], ["73.0.0.12"]),
    ({**DETECT, EXCLUSIONS: MATCHED}, [], []),
    ({**DETECT, EXCLUSIONS: ENGINE_BY_RULE + MATCHED}, [], ["73.0.0.12"]),
    ({**DETECT, EXCLUSIONS: f"# {ENGINE_BY_RULE}{MATCHED}"}, [], []),
    ({**REFUSE, EXCLUSIONS: MATCHED.replace("deny", "pass,log")}, [], []),
    ({**REFUSE, EXCLUSIONS: f"# {MATCHED}"}, [], []),
    ({**REFUSE, EXCLUSIONS: "# was here \\\n" + MATCHED.replace('" "', '" \\\n    "')}, [], ["73.0.0.12"]),
    ({**REFUSE, EXCLUSIONS: MATCHED.replace("@", "!@")}, [], ["73.0.0.11"]),
    ({**REFUSE, EXCLUSIONS: MATCHED.replace("@", "!@").replace("deny", "deny,chain") + ADMIN_PAGE}, [], []),
    ({**REFUSE, EXCLUSIONS: MATCHED.replace("deny", "chain,deny") + ADMIN_PAGE}, [], ["73.0.0.12"]),
    ({EXCLUSIONS: MATCHED}, [], ["73.0.0.12"]),
    ({SETUP: "SecRuleEngine Off\n", EXCLUSIONS: MATCHED}, [], []),
    ({SETUP: "SecRuleEngine DetectionOnly\nSecRuleEngine On\n", EXCLUSIONS: MATCHED}, [], ["73.0.0.12"]),
    ({**REFUSE, EXCLUSIONS: MATCHED, AFTER: DETECT[SETUP]}, [], []),
])
def test_an_address_counts_as_denied_only_where_a_deny_names_it_for_the_whole_site_and_refuses(files, by_nginx, by_either):
    customers = ["73.0.0.11", "73.0.0.12"]

    assert crs.nginx_denied(files, customers, WAF) == by_nginx, "only nginx spends an origin (user-orders #174)"
    assert crs.denied_addresses(files, customers, WAF) == by_either


def inline(rules):
    return f"modsecurity_rules '{rules}';\n"


@pytest.mark.parametrize("files, mode, denied", [
    ({**DETECT, SERVER: inline(REFUSE[SETUP] + MATCHED)}, "On", ["73.0.0.12"]),
    ({**DETECT, SERVER: inline(MATCHED) + inline(REFUSE[SETUP]) + inline(DETECT[SETUP])}, "On", ["73.0.0.12"]),
    ({**DETECT, HTTP: inline(REFUSE[SETUP] + MATCHED)}, "DetectionOnly", []),
    ({**REFUSE, HTTP: inline(MATCHED)}, "On", ["73.0.0.12"]),
    ({**REFUSE, SERVER: inline(DETECT[SETUP]), EXCLUSIONS: MATCHED}, "DetectionOnly", []),
    ({**DETECT, SERVER: f"location /x/ {{\n{inline(REFUSE[SETUP] + MATCHED)}}}\n"}, "DetectionOnly", ["73.0.0.12"]),
    ({**REFUSE, SERVER: f"location /x/ {{\n{inline('SecRuleEngine Off')}}}\n", EXCLUSIONS: MATCHED}, "On", ["73.0.0.12"]),
    ({**REFUSE, SERVER: f"location /admin/ {{\n{inline(MATCHED)}}}\n"}, "On", ["73.0.0.12"]),
    ({**REFUSE, SERVER: f"location /admin/ {{\n{inline(MATCHED.replace('@', '!@'))}}}\n"}, "On", []),
    ({**REFUSE, SERVER: inline(MATCHED.replace("@", "!@"))}, "On", ["73.0.0.11"]),
], ids=["the server's own", "the first the server names", "the http level's is ignored", "a rule at the http level",
        "the server's turns it off", "one location's own", "one location turned off", "a customer named in one location",
        "one location kept for some addresses", "the site kept for some addresses"])
def test_rules_inside_an_nginx_file_are_read_with_the_engine_mode_nginx_gives_them(files, mode, denied):
    files = {**EMPTY, **files}

    assert crs.rule_engine(files, WAF) == mode
    assert crs.denied_addresses(files, ["73.0.0.11", "73.0.0.12"], WAF) == denied


def test_detection_only_is_added_after_the_learner_s_own_crs_setup_once():
    files = {**EMPTY, SETUP: "SecRuleEngine On", HTTP: "deny all;\n"}

    added = crs.detection_only(files, WAF)

    assert added == {**files, SETUP: "SecRuleEngine On\nSecRuleEngine DetectionOnly\n"}
    assert crs.detection_only(added, WAF) == added


FLOODS = {
    "quoted include": '"include" ' * 20_000, "quoted hashes": 'add_header X "#"; ' * 11_000,
    "unterminated quote": '"' + "\\x" * 99_999, "quotes": "'\"" * 100_000, "continued lines": "\\\n" * 100_000,
    "carriage returns": "\r" * 200_000, "variables": "${" * 100_000, "inline rules": "modsecurity_rules " * 11_000,
    "tabs": "\t" * 199_000, "one long word": "a" * 200_000, "directive names": "limit_req_zone " * 13_000,
    "quoted names": '"limit_req" ' * 16_000, "zones": "limit_req_zone $binary_remote_addr " + "zone=" * 40_000 + ":1m;\n",
    "parameters": "limit_req_zone $binary_remote_addr " + "zone=a:1m " * 20_000 + ";\n", "hashes": "#" * 200_000,
}


@pytest.mark.parametrize("flood", FLOODS.values(), ids=FLOODS)
def test_reading_200_kb_a_defender_wrote_to_stall_the_reader_takes_under_a_second(flood):
    started = time.process_time()
    crs.refusals({SERVER: flood}, WAF)
    found = crs.limits_below({HTTP: ZONE + flood, SERVER: "limit_req zone=perip burst=3;\n"}, 90, 4)

    assert time.process_time() - started < 1
    assert found == [crs.Limit("perip", 120, 3)]
