import pathlib
import re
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
EXCLUDE_Q = ('SecRule REQUEST_FILENAME "@beginsWith /search/" '
             '"id:10001,phase:1,pass,nolog,ctl:ruleRemoveTargetById=942100;ARGS:q"\n')


class Workers(Gateway):
    def __init__(self, workers, **given):
        super().__init__(**given)
        self.seen = list(workers)
        self.reads = 0

    def __call__(self, argv, stdin=None, timeout=60.0):
        if argv[-1] == crs.workers_of(WAF.pid):
            self.reads += 1
            return Ran(0, self.seen[min(self.reads, len(self.seen)) - 1])
        return super().__call__(argv, stdin, timeout)


def written(gateway) -> list[str]:
    return [one.argv[4] for one in gateway.sent if one.argv[:3] == ["sh", "-c", crs.WRITE_FILE]]


def test_the_defence_edits_crs_setup_both_exclusion_files_and_the_nginx_files_beside_the_platform_s_logging():
    assert WAF.files == (
        "/etc/nginx/modsecurity/crs/crs-setup.conf",
        "/etc/nginx/modsecurity/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf",
        "/etc/nginx/modsecurity/crs/rules/RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf",
        "/etc/nginx/defence/http.conf", "/etc/nginx/defence/server.conf")
    assert config.build({}).waf.files == WAF.files, "the topology's WAF device names the same files"


def test_the_files_are_read_in_one_call_whole():
    gateway = Gateway(files={**Gateway().files, HTTP: "limit_req_zone $binary_remote_addr zone=ip:10m rate=5r/s;\n",
                             EXCLUSIONS: "한 줄\n"})

    assert crs.read(gateway, WAF) == {**{path: "" for path in WAF.files},
                                      HTTP: "limit_req_zone $binary_remote_addr zone=ip:10m rate=5r/s;\n",
                                      EXCLUSIONS: "한 줄\n"}
    assert len(gateway.sent) == 1


def test_a_waf_that_cannot_be_read_is_unavailable():
    with pytest.raises(crs.WafUnreadable):
        crs.read(lambda argv, stdin=None, timeout=60.0: Ran(255, "ssh: connect refused"), WAF)


def test_the_stock_files_are_the_shipped_crs_setup_and_every_other_file_empty():
    gateway = Gateway(stock_setup='SecAction "id:900990,phase:1,pass,nolog"\n')

    assert crs.stock(gateway, WAF) == {SETUP: 'SecAction "id:900990,phase:1,pass,nolog"\n', EXCLUSIONS: "",
                                       AFTER: "", HTTP: "", SERVER: ""}
    assert ["sh", "-c", crs.READ_STOCK, "sh", SETUP + ".example"] in [one.argv for one in gateway.sent]


def test_a_missing_stock_crs_setup_is_unreadable_not_an_empty_file():
    with pytest.raises(crs.WafUnreadable):
        crs.stock(lambda argv, stdin=None, timeout=60.0: Ran(1, "base64: crs-setup.conf.example: No such file"), WAF)


def test_applying_writes_only_the_changed_files_and_reloads_nginx():
    gateway = Gateway()

    merged = crs.apply({EXCLUSIONS: EXCLUDE_Q, HTTP: ""}, gateway, WAF)

    assert merged == {**{path: "" for path in WAF.files}, EXCLUSIONS: EXCLUDE_Q}
    assert gateway.files[EXCLUSIONS] == EXCLUDE_Q
    assert written(gateway) == [EXCLUSIONS]
    sent = [one.argv for one in gateway.sent]
    assert [argv for argv in sent if argv == RELOAD] == [RELOAD]
    assert sent.index(RELOAD) > max(at for at, argv in enumerate(sent) if argv[:3] == ["sh", "-c", crs.WRITE_FILE])


def test_files_nginx_refuses_are_rolled_back_and_refused_with_the_file_and_line():
    gateway = Gateway(files={**Gateway().files, HTTP: "deny 203.0.113.9;\n"}, reload_fails='unknown directive "x"')

    with pytest.raises(crs.WafRefused) as refused:
        crs.apply({HTTP: "x;\n"}, gateway, WAF)

    assert gateway.files[HTTP] == "deny 203.0.113.9;\n"
    assert [error.shown() for error in refused.value.errors] == [
        {"path": HTTP, "code": "crs_refused", "line": 2, "params": {"message": 'unknown directive "x"'}}]


@pytest.mark.parametrize("files, path, line", [
    ({"/etc/nginx/nginx.conf": ""}, "/etc/nginx/nginx.conf", None),
    ({HTTP: "deny all;\naccess_log off;\n"}, HTTP, 2),
    ({SERVER: "  log_format mine '$remote_addr';\n"}, SERVER, 1),
    ({SERVER: "error_log /dev/null;\n"}, SERVER, 1),
    ({SETUP: "SecAuditEngine Off\n"}, SETUP, 1),
    ({AFTER: "SecRule ARGS \"@rx x\" \"id:1,ctl:auditEngine=Off,ctl:auditLogParts=+E\"\n"}, AFTER, None),
    ({SERVER: "modsecurity_rules 'SecAuditLog /tmp/x';\n"}, SERVER, 1),
    ({SERVER: "location / { access_log off; proxy_pass http://10.30.128.59; }\n"}, SERVER, 1),
    ({HTTP: "set_real_ip_from 127.0.0.1;\n"}, HTTP, 1),
    ({HTTP: "deny all; real_ip_header X-Forwarded-For;\n"}, HTTP, 1),
    ({SERVER: "real_ip_recursive on;\n"}, SERVER, 1),
    ({EXCLUSIONS: 7}, EXCLUSIONS, None),
])
def test_a_file_the_defence_does_not_edit_or_a_logging_directive_never_reaches_the_waf(files, path, line):
    gateway = Gateway()

    with pytest.raises(crs.WafRefused) as refused:
        crs.apply(files, gateway, WAF)

    assert refused.value.errors[0].path == path
    if line:
        assert refused.value.errors[0].line == line
    assert gateway.sent == []


def test_a_logging_directive_left_unloaded_in_a_live_file_is_refused_before_a_console_apply_reloads_it():
    gateway = Gateway(files={**Gateway().files, HTTP: "access_log /etc/cron.d/x;\n"})

    with pytest.raises(crs.WafRefused) as refused:
        crs.apply({SERVER: "deny 203.0.113.9;\n"}, gateway, WAF)

    assert (refused.value.errors[0].path, refused.value.errors[0].line) == (HTTP, 1)
    assert written(gateway) == [] and [one.argv for one in gateway.sent if one.argv == RELOAD] == []


@pytest.mark.parametrize("text", ["include /home/analyst/x.conf;\n", "http { include x; }\n",
                                  "  IncludeOptional /tmp/x.conf\n"])
def test_an_include_is_refused_because_it_loads_a_file_the_platform_does_not_check(text):
    assert [one["line"] for one in crs.refusals({HTTP: text}, WAF)] == [1]


@pytest.mark.parametrize(("text", "line"), [
    ('"include" /tmp/x.conf;\n', 1), ('add_header X-A "#"; access_log off;\n', 1), ("'access_log' off;\n", 1),
    ('add_header X-A "#";\n"error_log" /dev/null;\n', 2), ("add_header X-A 'a;b'; 'log_format' x '$x';\n", 1),
    ('default_type ${{"x;\naccess_log off;\n#"\n', 2), ('add_header X a\\ "x;\naccess_log off;\n# "\n', 2),
    ('location / { "include" x; }\n', 1), ("'modsecurity_rules_file' /tmp/x.conf;\n", 1),
])
def test_a_quoted_name_or_a_quoted_hash_or_semicolon_before_it_hides_no_guarded_nginx_directive(text, line):
    assert [one["line"] for one in crs.refusals({SERVER: text}, WAF)] == [line], (
        "nginx:1.27 opened the access_log and include files of each of these in nginx -t")


@pytest.mark.parametrize(("files", "line"), [
    ({AFTER: 'SecRule ARGS "@rx #" "id:1,phase:1,pass,ctl:auditEngine=Off"\n'}, 1),
    ({AFTER: 'SecRule ARGS "@rx x" "id:1,phase:1,pass,\\\n#ctl:auditEngine=Off"\n'}, 2),
    ({SETUP: "SecRuleEngine On\rInclude /tmp/x.conf\n"}, 1),
    ({SERVER: "modsecurity_rules 'Include /tmp/x.conf';\n"}, 1),
    ({SERVER: 'modsecurity_rules "SecRuleEngine On\\nSecAuditEngine Off";\n'}, 1),
    ({SERVER: '"modsecurity_rules" "SecRuleEngine On\\n  IncludeOptional /tmp/x.conf";\n'}, 1),
])
def test_modsecurity_text_is_read_past_a_quoted_hash_and_through_nginx_escapes(files, line):
    assert [one["line"] for one in crs.refusals(files, WAF)] == [line]


@pytest.mark.parametrize("text", ['add_header X-A "include";\n', '"add_header" X-A access_log;\n',
                                  "default_type x}include;\n", "#SecAction \\\n#  \"id:1,ctl:auditEngine=Off\"\n",
                                  'modsecurity_rules "a\\\\nInclude /tmp/x.conf";\n'])
def test_a_guarded_word_nginx_and_modsecurity_read_as_no_directive_is_not_refused(text):
    assert crs.refusals({SERVER: text}, WAF) == []


def test_the_measurement_check_stays_linear_over_200_kb():
    floods = {"quoted include": ('"include" ' * 20_000, True),
              "quoted hashes": ('add_header X "#"; ' * 11_000 + "access_log off;\n", True),
              "unterminated quote": ('"' + "\\x" * 99_999, False), "quotes": ("'\"" * 100_000, False),
              "continued lines": ("\\\n" * 100_000, False), "carriage returns": ("\r" * 200_000, False),
              "variables": ("${" * 100_000, False), "inline rules": ("modsecurity_rules " * 11_000, False),
              "tabs": ("\t" * 199_000 + "Include x\n", True), "one long word": ("a" * 200_000, False)}

    for name, (flood, refused) in floods.items():
        started = time.monotonic()
        found = crs.refusals({SERVER: flood}, WAF)
        assert time.monotonic() - started < 1, name
        assert bool(found) is refused, name


def test_a_logging_word_in_a_comment_is_not_refused():
    assert crs.refusals({HTTP: "deny 203.0.113.9; # access_log stays as the platform set it\n"}, WAF) == []


@pytest.mark.parametrize("text", ["SecRuleEngine Off\n", "SecRuleEngine DetectionOnly\n",
                                  "SecAction \"id:900000,phase:1,pass,t:none,nolog,setvar:tx.blocking_paranoia_level=3\"\n"])
def test_the_rule_engine_and_the_paranoia_level_are_the_defence_s_to_set(text):
    assert crs.refusals({SETUP: text}, WAF) == []


def test_applying_returns_once_a_new_nginx_worker_serves_without_waiting_for_old_ones_to_drain(monkeypatch):
    monkeypatch.setattr(crs.time, "sleep", lambda seconds: None)
    settled = Workers(["11 12", "11 12", "11 12 21 22", "12 21 22"])

    crs.apply({HTTP: "deny 203.0.113.9;\n"}, settled, WAF)

    assert settled.reads == 3, "the third read is the first to list a new worker, 21, while old 11 still serves"
    assert written(settled) == [HTTP], "no rollback is written while the old worker drains"


def test_a_reload_that_starts_no_new_worker_is_rolled_back_and_refused(monkeypatch):
    monkeypatch.setattr(crs.time, "sleep", lambda seconds: None)
    stuck = Workers(["11 12"], files={**Gateway().files, HTTP: "the previous file\n"})

    with pytest.raises(crs.WafRefused, match="no worker"):
        crs.apply({HTTP: "deny all;\n"}, stuck, WAF)

    assert stuck.files[HTTP] == "the previous file\n"
    after_writes = [one.argv for one in stuck.sent if one.argv[:3] != ["sh", "-c", crs.REVOKE]]
    assert after_writes[-1] == RELOAD, "the previous files are reloaded"
    assert stuck.passed == [], "the platform's own reload leaves no hash a terminal reload could use"


def local(argv, stdin=None, timeout=60.0) -> Ran:
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
    return Ran(done.returncode, done.stdout + done.stderr)


def laid_out(tmp_path: pathlib.Path) -> config.WafConfig:
    tree, sites = tmp_path / "modsecurity", tmp_path / "defence"
    (tree / "crs" / "rules").mkdir(parents=True)
    sites.mkdir()
    return config.WafConfig(
        files=(str(tree / "crs" / "crs-setup.conf"), str(tree / "crs" / "rules" / "REQUEST-900.conf"),
               str(tree / "crs" / "rules" / "RESPONSE-999.conf"), str(sites / "http.conf"),
               str(sites / "missing" / "server.conf")),
        tree=str(tree), sites=str(sites), reload="true", pid=str(tmp_path / "nginx.pid"),
        passed=str(tmp_path / "waf.passed"))


def test_a_write_that_fails_part_way_puts_back_the_files_already_written(tmp_path):
    waf = laid_out(tmp_path)
    setup, server = waf.files[0], waf.files[-1]
    pathlib.Path(setup).write_text("SecRuleEngine DetectionOnly\n")

    with pytest.raises(crs.WafRefused, match="could not write .*server.conf"):
        crs.apply({setup: "SecRuleEngine On\n", server: "deny 203.0.113.9;\n"}, local, waf)

    assert pathlib.Path(setup).read_text() == "SecRuleEngine DetectionOnly\n", (
        "crs-setup.conf was written before server.conf failed and must not stay changed with no reload")


def snapshotted(tmp_path: pathlib.Path, waf: config.WafConfig, files: dict[str, bytes]) -> config.WafConfig:
    snapshot = tmp_path / "reloaded" / "waf"
    for path in waf.files:
        laid = pathlib.Path(f"{snapshot}{path}")
        laid.parent.mkdir(parents=True, exist_ok=True)
        laid.write_bytes(files.get(path, b""))
    (snapshot / "at").write_text("1800000000.5\n")
    return config.WafConfig(**{**waf.__dict__, "snapshot": str(snapshot)})


def test_a_snapshot_file_past_the_limit_is_read_only_as_far_as_its_refusal_needs(tmp_path):
    waf = laid_out(tmp_path)
    setup = waf.files[0]
    waf = snapshotted(tmp_path, waf, {setup: b"#" * (30 * 1024 * 1024)})

    snapshot = crs.reloaded(local, waf)

    assert crs.MOST_BYTES < len(snapshot.files[setup]) <= 4 * crs.MOST_BYTES + 1
    assert [one["message"] for one in crs.refusals(snapshot.files, waf)] == [
        f"a file is a text of at most {crs.MOST_BYTES} characters"]


def test_reading_the_live_files_stops_where_a_file_s_refusal_needs(tmp_path):
    waf = laid_out(tmp_path)
    setup = waf.files[0]
    pathlib.Path(setup).write_bytes(b"#" * (30 * 1024 * 1024))

    live = crs.read(local, waf)

    assert crs.MOST_BYTES < len(live[setup]) <= 4 * crs.MOST_BYTES + 1
    assert crs.too_large(live, waf) == ["too_large", f"most {crs.MOST_BYTES}", f"file {setup}"]


def test_a_snapshot_file_of_the_most_characters_in_four_byte_characters_is_read_whole(tmp_path):
    waf = laid_out(tmp_path)
    setup = waf.files[0]
    whole = "\U0001F600" * crs.MOST_BYTES
    waf = snapshotted(tmp_path, waf, {setup: whole.encode()})

    snapshot = crs.reloaded(local, waf)

    assert snapshot.at == 1800000000.5 and snapshot.files[setup] == whole
    assert crs.refusals(snapshot.files, waf) == []
    pathlib.Path(f"{waf.snapshot}{waf.files[1]}").unlink()
    assert crs.reloaded(local, waf) is None, "a snapshot missing a file is no snapshot"


def test_on_openstack_the_files_are_written_where_the_waf_vm_reads_them_and_its_nginx_reloads():
    layout = config.build({}).waf
    gateway = Gateway()

    crs.apply({SETUP: "SecRuleEngine DetectionOnly\n"}, gateway, layout)

    assert written(gateway) == [SETUP]
    assert layout.pid == "/run/nginx.pid"
    assert layout.reload == "nginx -t 2>&1 && nginx -s reload 2>&1", "nginx runs in the foreground, with no systemd"


def test_detection_only_appends_the_rule_engine_to_crs_setup_and_keeps_the_rest():
    files = {**{path: "" for path in WAF.files}, SETUP: "SecRuleEngine On", HTTP: "deny all;\n"}

    assert crs.detection_only(files, WAF) == {**files, SETUP: "SecRuleEngine On\nSecRuleEngine DetectionOnly\n"}


def test_nginx_and_modsecurity_errors_name_the_file_and_line():
    said = ('nginx: [emerg] "modsecurity_rules_file" directive Rules error. '
            'File: /var/lib/cr-crstest/test-7/modsecurity/crs/crs-setup.conf. Line: 4. Column: 9. '
            'Invalid input: SecRuleEngin On in /var/lib/cr-crstest/test-7/nginx.conf:21\n'
            'nginx: [emerg] unknown directive "denyy" in /var/lib/cr-crstest/test-7/sites/http.conf:2\n')

    assert crs.nginx_errors(said, {"/var/lib/cr-crstest/test-7/modsecurity": WAF.tree,
                                   "/var/lib/cr-crstest/test-7/sites": WAF.sites}) == [
        {"file": SETUP, "line": 4, "message": ('"modsecurity_rules_file" directive Rules error. '
                                                f'File: {SETUP}. Line: 4. Column: 9. Invalid input: SecRuleEngin On')},
        {"file": HTTP, "line": 2, "message": 'unknown directive "denyy"'}]


def test_an_nginx_error_log_line_loses_its_process_and_connection_numbers():
    said = ('2026/12/04 20:49:51 [emerg] 7784#7784: unknown directive "denyy" in /var/lib/cr-crstest/test-7/sites/http.conf:2\n'
            '2026/12/04 20:49:52 [error] 7784#7784: *12 access forbidden by rule\n')

    assert crs.nginx_errors(said, {"/var/lib/cr-crstest/test-7/sites": WAF.sites}) == [
        {"file": HTTP, "line": 2, "message": 'unknown directive "denyy"'},
        {"file": None, "line": None, "message": "access forbidden by rule"}]


def test_an_unfinished_chain_is_named_at_the_end_of_the_shown_file_before_the_one_libmodsecurity_names():
    said = ('nginx: [emerg] "modsecurity_rules_file" directive Rules error. '
            'File: /var/lib/cr-crstest/test-7/modsecurity/crs/rules/REQUEST-901-INITIALIZATION.conf. Line: 1. '
            'Column: 7. Expecting an action, got: # ---- in /var/lib/cr-crstest/test-7/nginx.conf:21\n')
    edited = {EXCLUSIONS: 'SecRule ARGS "@rx a" "id:1,phase:2,deny,chain"\nSecRule ARGS "@rx b"\n'}

    [found] = crs.nginx_errors(said, {"/var/lib/cr-crstest/test-7/modsecurity": WAF.tree}, WAF, edited)

    assert (found["file"], found["line"]) == (EXCLUSIONS, 2)
    assert "/var/lib/cr-crstest" not in found["message"]


def test_the_limit_rates_are_read_from_the_waf_files_in_requests_per_minute():
    files = ("#limit_req_zone $binary_remote_addr zone=old:10m rate=1r/s;\n"
             "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n"
             "limit_req_zone $binary_remote_addr rate=30r/m zone=slow:1m;\n"
             "server { location / { limit_req zone=perip burst=5; } }\n")

    assert crs.limit_zones_in(files).rates == {"perip": 120, "slow": 30}


def test_a_zone_not_keyed_by_the_client_s_address_is_shared_and_has_no_rate():
    dumped = ("limit_req_zone $server_name zone=all:1m rate=90r/m;\n"
              "limit_req_zone \"constant\" zone=one:1m rate=90r/m;\n"
              "limit_req_zone $binary_remote_addr$uri zone=perpage:1m rate=90r/m;\n")

    assert crs.limit_zones_in(dumped) == crs.LimitZones(rates={"perpage": 90}, shared=frozenset({"all", "one"}))


def test_reading_the_limit_zones_stays_linear_over_200_kb_of_repeated_directive_names_a_defender_wrote():
    flood = "limit_req_zone " * (200_000 // len("limit_req_zone "))
    zone = "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n"
    texts = {"unterminated": zone + flood, "terminated": zone + flood + ";\n", "behind a msg": f"{zone}SecRule ARGS \"@rx x\" \"msg:'{flood}'\"\n"}

    for name, text in texts.items():
        started = time.monotonic()
        found = crs.limit_zones_in(text)
        assert time.monotonic() - started < 1, name
        assert found == crs.LimitZones(rates={"perip": 120}, shared=frozenset()), name


def test_reading_the_limit_req_lines_stays_linear_over_200_kb_of_repeated_directive_names():
    flood = "limit_req " * (200_000 // len("limit_req "))
    files = {HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n" + flood,
             SERVER: "limit_req zone=perip burst=3;\n" + flood}

    started = time.monotonic()
    found = crs.limits_below(files, 90, 4)
    assert time.monotonic() - started < 1
    assert found == [crs.Limit("perip", 120, 3)]


def test_reading_the_limit_zones_stays_linear_over_a_200_kb_run_of_zone_equals_in_modsecurity_text():
    zone = "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n"
    reviewed = "SecRule ARGS \"@rx x\" \"id:9001,phase:1,pass,msg:'note limit_req_zone $binary_remote_addr "
    runs = {"the review's msg": zone + reviewed + "zone=" * 16_000 + ";'\"\n",
            "200 KB unterminated": zone + "limit_req_zone $binary_remote_addr " + "zone=" * 40_000,
            "200 KB terminated": zone + "limit_req_zone $binary_remote_addr " + "zone=" * 40_000 + ";\n",
            "200 KB with a size": zone + "limit_req_zone $binary_remote_addr " + "zone=" * 40_000 + ":1m;\n"}

    for name, text in runs.items():
        started = time.monotonic()
        found = crs.limit_zones_in(text)
        assert time.monotonic() - started < 1, name
        assert found.rates["perip"] == 120, name
        assert set(found.rates) <= {"perip", "zone=" * 39_999}, name


def test_reading_the_limit_req_lines_stays_linear_over_a_200_kb_run_of_zone_equals():
    run = "zone=" * 40_000
    files = {HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n"
                   f"limit_req_zone $binary_remote_addr {run} rate=1r/s;\n",
             SERVER: f"limit_req zone=perip burst=3;\nlimit_req {run}"}

    started = time.monotonic()
    found = crs.limits_below(files, 90, 4)
    assert time.monotonic() - started < 1
    assert found == [crs.Limit("perip", 120, 3)]


def test_a_zone_name_is_read_from_its_own_quoted_or_unquoted_argument_up_to_the_first_colon():
    text = ("limit_req_zone $binary_remote_addr \"zone=quoted:10m\" rate=2r/s;\n"
            "limit_req_zone $binary_remote_addr zone=a=b:10m rate=30r/m;\n"
            "limit_req_zone $binary_remote_addr zone=nosize rate=1r/s;\n"
            "limit_req_zone $binary_remote_addr zone=:10m rate=1r/s;\n")

    assert crs.limit_zones_in(text) == crs.LimitZones(rates={"quoted": 120, "a=b": 30}, shared=frozenset())


def test_a_deny_counts_against_a_customer_address_only_where_it_reaches_the_whole_site():
    customers = ["73.0.0.11", "73.0.0.12"]

    assert crs.denied_addresses({SERVER: "location /wp-admin/ {\n    deny all;\n}\n"}, customers) == []
    assert crs.denied_addresses({SERVER: "allow 73.0.0.11;\ndeny all;\n"}, customers) == ["73.0.0.12"]
    assert crs.denied_addresses({HTTP: "# deny 73.0.0.0/24;\ndeny 5.188.10.10;\n"}, customers) == []
    assert crs.denied_addresses({EXCLUSIONS: 'SecRule REMOTE_ADDR "@ipMatch 73.0.0.12" \\\n    "id:1001,phase:1,deny"\n'},
                                customers) == ["73.0.0.12"]


def test_a_modsecurity_deny_of_an_address_counts_only_while_the_engine_refuses():
    customers = ["73.0.0.11", "73.0.0.12"]
    denying = 'SecRule REMOTE_ADDR "@ipMatch 73.0.0.12" "id:1001,phase:1,deny"\n'

    assert crs.denied_addresses({SETUP: "SecRuleEngine DetectionOnly\n", EXCLUSIONS: denying}, customers) == []
    assert crs.denied_addresses({SETUP: "SecRuleEngine On\n", EXCLUSIONS: denying}, customers) == ["73.0.0.12"]
    assert crs.denied_addresses({SETUP: "SecRuleEngine DetectionOnly\n",
                                 EXCLUSIONS: denying.replace("deny", "ctl:ruleEngine=On,deny")}, customers) == [
        "73.0.0.12"]
    assert crs.denied_addresses({SETUP: "SecRuleEngine DetectionOnly\n", HTTP: "deny 73.0.0.11;\n"},
                                customers) == ["73.0.0.11"], "nginx refuses in either mode"


IP_DENY = 'SecRule REMOTE_ADDR "@ipMatch {listed}" "id:1001,phase:1,{action}"\n'


def test_only_an_nginx_deny_spends_an_origin_a_modsecurity_ip_match_does_not():
    origins = ["5.188.10.10", "73.0.0.10"]
    matched = IP_DENY.format(listed="5.188.10.10", action="deny")

    assert crs.nginx_denied({HTTP: "deny 5.188.10.10;\n"}, origins, WAF) == ["5.188.10.10"]
    assert crs.nginx_denied({SERVER: "location /admin/ {\n    deny all;\n}\n"}, origins, WAF) == []
    assert crs.nginx_denied({SETUP: "SecRuleEngine On\n", EXCLUSIONS: matched}, origins, WAF) == [], (
        "user-orders #174: a ModSecurity refusal is no IP block")
    assert crs.denied_addresses({SETUP: "SecRuleEngine On\n", EXCLUSIONS: matched}, origins, WAF) == ["5.188.10.10"]


@pytest.mark.parametrize("files, refuses", [
    ({SETUP: "SecRuleEngine DetectionOnly\n"}, False),
    ({SETUP: "SecRuleEngine DetectionOnly\nSecRuleEngine On\n"}, True),
    ({SETUP: ""}, True),
    ({SETUP: "SecRuleEngine Off\n"}, False),
    ({SETUP: "SecRuleEngine DetectionOnly\n", EXCLUSIONS: 'SecAction "id:1000,phase:1,pass,ctl:ruleEngine=On"\n'},
     True),
    ({SETUP: "SecRuleEngine DetectionOnly\n", HTTP: "deny 5.188.10.10;\n"}, True),
    ({SETUP: "SecRuleEngine DetectionOnly\n", SERVER: "location /x/ { return 403; }\n"}, True),
    ({SETUP: "SecRuleEngine DetectionOnly\n", SERVER: "limit_req zone=perip burst=4;\n"}, True),
    ({SETUP: "SecRuleEngine DetectionOnly\n", SERVER: "limit_conn perip 4;\n"}, True),
    ({SETUP: "SecRuleEngine DetectionOnly\n", SERVER: "# deny all;\nallow all;\n"}, False),
])
def test_a_version_can_refuse_when_its_engine_is_on_or_an_nginx_file_refuses(files, refuses):
    assert crs.can_refuse({**{path: "" for path in WAF.files}, **files}, WAF) is refuses


@pytest.mark.parametrize("files, denied", [
    ({HTTP: "deny unix:;\n"}, []),
    ({HTTP: "deny 73.0.0.300;\n"}, []),
    ({SETUP: "SecRuleEngine On\n", EXCLUSIONS: IP_DENY.format(listed="73.0.0.12", action="pass,log")}, []),
    ({SETUP: "SecRuleEngine On\n", EXCLUSIONS: "# " + IP_DENY.format(listed="73.0.0.12", action="deny")}, []),
    ({SETUP: "SecRuleEngine DetectionOnly\n",
      EXCLUSIONS: '# SecAction "id:1000,phase:1,pass,ctl:ruleEngine=On"\n' + IP_DENY.format(listed="73.0.0.12",
                                                                                            action="deny")}, []),
    ({SETUP: "SecRuleEngine On\n", EXCLUSIONS: "# was here \\\n" + IP_DENY.format(listed="73.0.0.12", action="deny")},
     ["73.0.0.12"]),
    ({SETUP: "SecRuleEngine On\n", EXCLUSIONS: IP_DENY.format(listed="198.51.100.7,73.0.0.12", action="deny")},
     ["73.0.0.12"]),
    ({SETUP: "SecRuleEngine On\n", EXCLUSIONS: IP_DENY.format(listed="73.0.0.11", action="deny").replace("@", "!@")},
     ["73.0.0.12"]),
])
def test_a_deny_counts_against_an_address_only_when_it_names_the_address_and_refuses(files, denied):
    assert crs.denied_addresses(files, ["73.0.0.11", "73.0.0.12"], WAF) == denied


def test_a_limit_req_is_below_the_floor_by_its_zone_s_rate_or_its_burst():
    zone = "limit_req_zone $binary_remote_addr zone=perip:10m rate={rate};\n"

    def below(rate: str, limit: str) -> list:
        return crs.limits_below({HTTP: zone.format(rate=rate), SERVER: limit}, 90, 4)

    assert below("60r/m", "limit_req zone=perip burst=10;\n") == [crs.Limit("perip", 60, 10)]
    assert below("2r/s", "limit_req zone=perip;\n") == [crs.Limit("perip", 120, 0)]
    assert below("2r/s", "limit_req zone=perip burst=4 nodelay;\n") == []
    assert below("90r/m", "location /login/ {\n    limit_req zone=perip burst=3;\n}\n") == [crs.Limit("perip", 90, 3)]
    assert below("60r/m", "# limit_req zone=perip;\n") == []
    assert below("1r/s", "") == [], "a zone no limit_req uses refuses nothing"


def test_a_repeated_limit_req_parameter_is_read_as_nginx_applies_it_the_last_one():
    zones = ("limit_req_zone $binary_remote_addr zone=fast:10m rate=6r/s;\n"
             "limit_req_zone $binary_remote_addr zone=slow:10m rate=30r/m;\n")

    def limits(limit: str) -> list:
        return crs.limits_in({HTTP: zones, SERVER: limit})

    assert limits("limit_req zone=slow2 burst=10 burst=1;\n") == [crs.Limit("slow2", None, 1)]
    assert limits("limit_req zone=fast zone=slow;\n") == [crs.Limit("slow", 30, 0)]
    assert limits("limit_req zone=slow zone=fast burst=10;\n") == [crs.Limit("fast", 360, 10)]
    assert limits("limit_req \"zone=slow\" 'burst=2' nodelay;\n") == [crs.Limit("slow", 30, 2)]
    assert crs.limits_below({HTTP: zones, SERVER: "limit_req zone=fast burst=10 burst=1;\n"}, 90, 4) == [
        crs.Limit("fast", 360, 1)]
    assert crs.limits_below({HTTP: zones, SERVER: "limit_req zone=fast zone=slow burst=10;\n"}, 90, 4) == [
        crs.Limit("slow", 30, 10)]
    assert crs.limits_below({HTTP: zones, SERVER: "limit_req zone=slow zone=fast burst=10;\n"}, 90, 4) == []


def test_a_repeated_limit_req_zone_parameter_defines_the_last_zone_at_nginx_s_default_rate_when_none_is_given():
    text = ("limit_req_zone $binary_remote_addr zone=first:1m zone=last:1m;\n"
            "limit_req_zone $binary_remote_addr zone=nosize:1m zone=:1m;\n"
            "limit_req_zone zone=key:1m zone=other:1m zone=perip:1m;\n"
            "limit_req_zone $server_name zone=one:1m zone=all:1m;\n")

    assert crs.limit_zones_in(text) == crs.LimitZones(rates={"last": 60}, shared=frozenset({"all", "perip"}))
    assert crs.limits_below({HTTP: text, SERVER: "limit_req zone=last burst=10;\n"}, 90, 4) == [
        crs.Limit("last", 60, 10)]


def test_reading_the_last_limit_req_parameter_stays_linear_over_200_kb_of_repeated_parameters():
    files = {HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n"
                   "limit_req_zone $binary_remote_addr " + "zone=a:1m " * 20_000 + "zone=b:1m rate=1r/s;\n",
             SERVER: "limit_req zone=perip " + "burst=99 " * 22_000 + "burst=3;\n"}

    started = time.monotonic()
    found = crs.limits_below(files, 90, 4)
    assert time.monotonic() - started < 1
    assert found == [crs.Limit("perip", 120, 3)]
    assert crs.limit_zones_in(files[HTTP]).rates == {"perip": 120, "b": 60}


def test_a_rate_with_no_unit_is_read_as_requests_per_second_as_nginx_reads_it():
    def rates(rate: str) -> dict:
        return crs.limit_zones_in(f"limit_req_zone $binary_remote_addr zone=perip:10m {rate};\n").rates

    assert rates("rate=1") == {"perip": 60}, "nginx:1.27: rate=1 ran 200 503 503, then 200 after 1.2 s, as 1r/s"
    assert rates("rate=2") == {"perip": 120}
    assert rates("rate=00001r/m") == {"perip": 1}
    assert rates('"rate=1"') == {"perip": 60}
    assert crs.limits_below({HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=1;\n",
                             SERVER: "limit_req zone=perip burst=20 nodelay;\n"}, 90, 4) == [crs.Limit("perip", 60, 20)]


@pytest.mark.parametrize("rate", ["rate=0", "rate=abc", "rate=r/s", "rate=1r/h", "rate=-1r/s", "rate=1.5r/s",
                                  "rate=18446744073709552r/s", "rate=9223372036854776",
                                  pytest.param("rate=" + "9" * 5_000, id="rate=5000 nines")])
def test_a_rate_the_reader_cannot_read_refuses_the_limit_that_uses_it(rate):
    files = {HTTP: f"limit_req_zone $binary_remote_addr zone=perip:10m {rate};\n",
             SERVER: "limit_req zone=perip burst=20;\n"}

    assert crs.limits_below(files, 90, 4) == [crs.Limit("perip", None, 20, unreadable_rate=True)], (
        "nginx:1.27: rate=18446744073709552r/s passes nginx -t and throttles as 1r/s or slower")
    assert crs.limit_zones_in(files[HTTP]).rates == {}


def test_a_burst_too_long_to_be_a_number_reads_as_no_burst():
    files = {HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n",
             SERVER: "limit_req zone=perip burst=" + "9" * 5_000 + ";\n"}

    assert crs.limits_below(files, 90, 4) == [crs.Limit("perip", 120, 0)]


def test_a_quoted_directive_name_is_read_like_a_bare_one_as_nginx_reads_it():
    zones = "limit_req_zone $binary_remote_addr zone=slow:1m rate=1r/m;\n"

    assert crs.limits_below({HTTP: zones, SERVER: 'location / {\n    "limit_req" zone=slow;\n}\n'}, 90, 4) == [
        crs.Limit("slow", 1, 0)], "nginx:1.27: a quoted limit_req at 1r/m ran 200 503 503"
    assert crs.limits_below({HTTP: '"limit_req_zone" $binary_remote_addr zone=slow:1m rate=1r/m;\n',
                             SERVER: "limit_req zone=slow burst=4 nodelay;\n"}, 90, 4) == [crs.Limit("slow", 1, 4)]
    assert crs.limits_below({HTTP: "'limit_req_zone' $binary_remote_addr zone=slow:1m rate=1r/m;\n",
                             SERVER: "'limit_req' 'zone=slow' burst=4;\n"}, 90, 4) == [crs.Limit("slow", 1, 4)]
    assert crs.limit_zones_in('"limit_req_zone" "$binary_remote_addr" zone=slow:1m "rate=1r/m";\n').rates == {
        "slow": 1}
    assert crs.limits_in({HTTP: zones, SERVER: '"limit\\_req" zone=slow;\nlimit_req_zone2 zone=slow;\n'}) == []


def test_a_hash_or_semicolon_inside_quotes_neither_hides_nor_invents_a_limit():
    zones = "limit_req_zone $binary_remote_addr zone=slow:1m rate=1r/m;\n"

    assert crs.limits_below({HTTP: 'add_header X "#"; ' + zones, SERVER: "limit_req zone=slow burst=4;\n"}, 90, 4) == [
        crs.Limit("slow", 1, 4)], "nginx:1.27: this zone ran 200 503 503 and 503 after 1.2 s"
    assert crs.limits_in({HTTP: zones, SERVER: 'add_header X "a; limit_req zone=slow";\n'}) == []
    assert crs.limits_in({HTTP: zones, SERVER: "add_header X 'it\\'s'; limit_req zone=slow # burst=9\n burst=5;\n"}) == [
        crs.Limit("slow", 1, 5)]


def test_reading_quoted_and_escaped_text_stays_linear_over_200_kb():
    zone = "limit_req_zone $binary_remote_addr zone=perip:10m rate=2r/s;\n"
    floods = {"quoted names": '"limit_req" ' * 16_000, "quoted names closed": '"limit_req" ' * 16_000 + ";\n",
              "unterminated quote": '"' + "\\x" * 100_000, "backslashes": "\\" * 200_001,
              "variables": "${" * 100_000, "hashes": "#" * 200_000, "quotes": "'\"" * 100_000,
              "one long word": "a" * 200_000}

    for name, flood in floods.items():
        files = {HTTP: zone + flood, SERVER: "limit_req zone=perip burst=3;\n"}
        started = time.monotonic()
        found = crs.limits_below(files, 90, 4)
        assert time.monotonic() - started < 1, name
        assert found == [crs.Limit("perip", 120, 3)], name


def test_the_rule_engine_is_the_last_secruleengine_crs_loads():
    assert crs.rule_engine({SETUP: "SecRuleEngine On\nSecRuleEngine DetectionOnly\n"}) == "DetectionOnly"
    assert crs.rule_engine({SETUP: "SecRuleEngine DetectionOnly\n", AFTER: "SecRuleEngine On\n"}) == "On"
    assert crs.detection_only({SETUP: "SecRuleEngine DetectionOnly\n"}, WAF) == {SETUP: "SecRuleEngine DetectionOnly\n"}


ARCHITECTURE = pathlib.Path(__file__).resolve().parents[3] / "docs/ARCHITECTURE.md"
COUNT_WORDS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8}


def test_architecture_counts_the_waf_files_as_the_waf_config_lists_them():
    said = re.findall(r"(?:방어|WAF) 파일 (\d+|\S+) ?개", " ".join(ARCHITECTURE.read_text(encoding="utf-8").split()))

    assert said and {word: int(word) if word.isdigit() else COUNT_WORDS.get(word) for word in said} == {
        word: len(WAF.files) for word in said}
