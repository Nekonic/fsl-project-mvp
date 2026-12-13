import re
import subprocess
import time
from pathlib import Path

import pytest

from cr.config import WafConfig
from sandbox import crs
from sandbox.runner import Ran

ROOT = Path(__file__).resolve().parents[2]
NGINX = ROOT / "deploy/roles/waf/nginx"
SURICATASC = ROOT / "deploy/roles/infra/suricatasc"
SETUP, EXCLUSIONS, AFTER, HTTP, SERVER = WafConfig().files
SHA = "a" * 64


def functions(wrapper: Path, *names: str) -> str:
    text = wrapper.read_text()
    return "".join(re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, re.M | re.S)[0] for name in names)


def assignments(wrapper: Path, *names: str) -> str:
    text = wrapper.read_text()
    return "".join(re.search(rf"^{name}=.*\n", text, re.M)[0] for name in names)


def laid_out(root: Path, files: dict[str, str]) -> Path:
    for path in WafConfig().files:
        (root / path.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
        (root / path.lstrip("/")).write_text(files.get(path, ""))
    return root


def limited(root: Path) -> bool:
    script = (assignments(NGINX, "SITE_FILES") + functions(NGINX, "nginx_read", "site_directives", "limited") + 'limited "$1"')
    return subprocess.run(["sh", "-c", script, "sh", str(root)], capture_output=True).returncode == 0


@pytest.mark.parametrize(("files", "asks"), [
    ({SETUP: "SecRuleEngine On\n"}, False),
    ({HTTP: "deny 73.0.0.11;\n"}, False),
    ({SERVER: "location /wp-admin/ {\n    deny all;\n}\n"}, False),
    ({HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=120r/m;\n"}, True),
    ({HTTP: "limit_req_zone $binary_remote_addr\n    zone=perip:10m rate=120r/m;\n"}, True),
    ({SERVER: "location / {\n    limit_req zone=perip burst=5;\n}\n"}, True),
    ({HTTP: "limit_conn_zone $binary_remote_addr zone=held:10m;\n"}, False),
    ({HTTP: "# limit_req zone=perip;\n"}, False),
    ({SERVER: 'add_header X-Note "limit_req";\n'}, False),
    ({SERVER: 'location / {\n    "limit_req" zone=slow;\n}\n'}, True),
    ({SERVER: "'limit_req' zone=slow burst=4;\n"}, True),
    ({HTTP: '"limit_req_zone" $binary_remote_addr zone=slow:1m rate=1r/m;\n'}, True),
    ({HTTP: "add_header X \"#\"; 'limit_req_zone' $binary_remote_addr zone=slow:1m rate=1;\n"}, True),
    ({SERVER: '"add_header" X-Note limit_req;\n'}, False),
    ({SERVER: '"limit_req_zones" zone=slow;\n'}, False),
])
def test_a_reload_asks_the_platform_only_when_the_site_files_hold_a_limit_req(tmp_path, files, asks):
    assert limited(laid_out(tmp_path, files)) is asks, (
        "user 2026-12-06: 저거 실전 환경에서는 보여주면 안돼; the floor is the one check kept")


@pytest.mark.parametrize(("flood", "asks"), [
    pytest.param('"limit_req" ' * 16_000 + ";\n", True, id="quoted names"),
    pytest.param('"' + "\\x" * 100_000, False, id="unterminated quote"),
    pytest.param("'\"" * 100_000, False, id="quotes"),
    pytest.param("add_header X-Note limit_req;\n" * 7_000, False, id="lines"),
])
def test_finding_a_quoted_limit_stays_linear_over_200_kb(tmp_path, flood, asks):
    root = laid_out(tmp_path, {SERVER: flood})
    started = time.monotonic()
    assert limited(root) is asks
    assert time.monotonic() - started < 5


def measured(given: Path) -> bool:
    script = functions(NGINX, "nginx_read", "modsecurity_read", "measured") + 'measured "$1"'
    return subprocess.run(["sh", "-c", script, "sh", str(given)], capture_output=True).returncode == 0


GUARDED = sorted(crs.NGINX_MEASUREMENT | crs.NGINX_LOADING)
WRITTEN = ["{}", '"{}"', "'{}'"]
BEFORE = ["", 'add_header X-A "#"; ', "add_header X-A 'a;b'; ", 'add_header X-A "a\\"#;"; ']


@pytest.mark.parametrize("name", GUARDED)
def test_the_wrapper_finds_a_guarded_directive_bare_or_quoted_after_a_quoted_hash_or_semicolon(tmp_path, name):
    for before in BEFORE:
        for written in WRITTEN:
            given = tmp_path / "server.conf"
            text = before + written.format(name) + " /tmp/x.conf;\n"
            given.write_text(text)
            assert measured(given), text
            assert crs.measurement_in(str(given), text), text


@pytest.mark.parametrize("text", [
    '"include" /tmp/x.conf;\n', 'add_header X-A "#"; access_log off;\n', "'access_log' off;\n",
    'default_type ${{"x;\naccess_log off;\n#"\n', 'add_header X a\\ "x;\naccess_log off;\n# "\n',
    "modsecurity_rules 'Include /tmp/x.conf';\n", 'modsecurity_rules "SecRuleEngine On\\nSecAuditEngine Off";\n',
    'SecRule ARGS "@rx #" "id:1,ctl:auditEngine=Off"\n', 'SecRule ARGS "@rx x" "id:1,\\\n#ctl:auditEngine=Off"\n',
    "SecRuleEngine On\rInclude /tmp/x.conf\n",
])
def test_the_wrapper_reads_the_files_as_nginx_and_modsecurity_do(tmp_path, text):
    given = tmp_path / "server.conf"
    given.write_text(text)

    assert measured(given) and crs.measurement_in(str(given), text)


@pytest.mark.parametrize("text", [
    'add_header X-A "include";\n', '"add_header" X-A access_log;\n', "deny 203.0.113.9; # access_log off\n",
    "# SecAuditEngine Off\n", 'default_type x}include;\n', "modsecurity_rules 'SecRuleEngine On';\n",
    "#SecAction \\\n#  \"id:900000,ctl:auditEngine=Off\"\n",
])
def test_the_wrapper_lets_a_guarded_word_through_where_nginx_reads_no_directive(tmp_path, text):
    given = tmp_path / "server.conf"
    given.write_text(text)

    assert not measured(given) and not crs.measurement_in(str(given), text)


MEASUREMENT_FLOODS = {
    "quoted include": ('"include" ' * 20_000, True),
    "quoted hashes then access_log": ('add_header X "#"; ' * 11_000 + "access_log off;\n", True),
    "single quoted names": ("'access_log' " * 15_000, True),
    "unterminated quote": ('"' + "\\x" * 100_000, False),
    "quotes": ("'\"" * 100_000, False),
    "continued lines": ("\\\n" * 100_000, False),
    "carriage returns": ("\r" * 200_000, False),
    "variables": ("${" * 100_000, False),
    "inline rules names": ("modsecurity_rules " * 11_000, False),
    "inline escapes": ('modsecurity_rules "' + "a\\n" * 66_000 + '";\n', False),
    "continued comments": ("#\\\n" * 66_000, False),
    "one long word": ("a" * 200_000, False),
    "backslashes": ("\\" * 200_001, False),
    "tabs before an include": ("\t" * 200_000 + "Include x\n", True),
}


@pytest.mark.parametrize("name", MEASUREMENT_FLOODS)
def test_the_measurement_check_stays_linear_over_200_kb(tmp_path, name):
    flood, refused = MEASUREMENT_FLOODS[name]
    given = tmp_path / "server.conf"
    given.write_text(flood)

    started = time.monotonic()
    assert measured(given) is refused
    assert time.monotonic() - started < 5
    started = time.monotonic()
    assert bool(crs.measurement_in(str(given), flood)) is refused
    assert time.monotonic() - started < 1


def test_the_platform_s_own_reload_and_a_listed_sha_skip_the_ask():
    wrapper = NGINX.read_text()
    reload = wrapper[wrapper.index("trap handed_back EXIT"):]

    assert 'if ! listed "$sha" && limited "$staged"; then\n  asked_floor "$sha"\nfi' in reload


def test_the_wrapper_prints_no_normal_request_no_mistake_and_no_checking_line():
    wrapper = NGINX.read_text()

    for gone in ("정상 요청", "실수", "검사 중\"", "deny함", "STARTED", "blocking"):
        assert gone not in wrapper, gone


def test_the_wrapper_waits_on_no_answer_file_in_a_loop_and_holds_no_claim():
    wrapper = NGINX.read_text()

    for gone in ("CLAIMED", "RESULT", "GRACE", "waf.claimed", "waf.result", "checked()", "sleep 1"):
        assert gone not in wrapper, gone
    asking = re.search(r"^asked_floor\(\) \{\n.*?^\}\n", wrapper, re.M | re.S)[0]
    assert (asking.index('mv "$REQUEST.new" "$REQUEST"') < asking.index("logger -t cr_notice waf-floor")
            < asking.index('timeout "$WAIT" cat "$ANSWERS"')), (
        "the request is in place before the platform is told, and the wrapper reads the platform's answer once")


def test_the_wrapper_tells_the_platform_of_a_reload_only_after_the_snapshot_is_in_place():
    wrapper = NGINX.read_text()
    reload = wrapper[wrapper.index("trap handed_back EXIT"):]

    assert reload.rstrip().endswith('mv "$staged" "$SNAPSHOT"\nlogger -t cr_notice waf-reload || true')
    assert reload.count("logger -t cr_notice") == 1, "nginx -t and -T tell the platform nothing"


def local(argv, stdin=None, timeout=60.0) -> Ran:
    ran = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
    return Ran(ran.returncode, ran.stdout + ran.stderr)


def at(tmp_path: Path) -> WafConfig:
    return WafConfig(asked=str(tmp_path / "waf.request"), answers=str(tmp_path / "waf.answer"))


def waiting(tmp_path: Path, wait: int = 20) -> subprocess.Popen:
    config = at(tmp_path)
    script = (f"REQUEST={config.asked}\nANSWERS={config.answers}\nWAIT={wait}\nTOLD={tmp_path / 'told'}\n"
              'logger() { printf "%s\\n" "$*" >> "$TOLD"; }\n'
              + functions(NGINX, "told", "shown", "asked_floor") + 'asked_floor "$1"; echo reloading')
    return subprocess.Popen(["sh", "-c", script, "sh", SHA], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def asked(config: WafConfig) -> str | None:
    for _ in range(100):
        found = crs.reload_asked(local, config)
        if found:
            return found
        time.sleep(0.05)
    return None


def test_a_reload_the_platform_passes_goes_ahead(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path)

    assert asked(config) == SHA
    crs.answer_floor(local, config, SHA, ["pass"])
    out, err = reload.communicate(timeout=10)

    assert reload.returncode == 0 and out == "reloading\n"
    assert err == ""
    assert (tmp_path / "told").read_text() == "-t cr_notice waf-floor\n"
    assert not Path(config.asked).exists() and not Path(config.answers).exists()


def test_a_limit_req_below_the_floor_is_refused_naming_the_floor(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path)

    assert asked(config) == SHA
    crs.answer_floor(local, config, SHA, ["floor", "least 90 4", "limit perip 60 0"])
    _, err = reload.communicate(timeout=10)

    assert reload.returncode == 1
    assert err.splitlines() == ["적용하지 않음. limit_req 하한보다 낮음.", "  하한 rate=90r/m burst=4",
                                    "  zone=perip rate=60r/m burst=0"]
    assert "실수" not in err


def test_a_defence_file_over_the_cap_is_refused_naming_the_cap_and_the_file(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path)

    assert asked(config) == SHA
    crs.answer_floor(local, config, SHA, ["too_large", "most 200000", f"file {HTTP}"])
    _, err = reload.communicate(timeout=10)

    assert reload.returncode == 1
    assert err.splitlines() == ["적용하지 않음. 200000자보다 긴 방어 파일이 있음.", f"  {HTTP}"]


def test_an_answer_to_another_request_is_refused_as_unread(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path)

    assert asked(config) == SHA
    crs.answer_floor(local, config, "b" * 64, ["pass"])
    out, err = reload.communicate(timeout=10)

    assert reload.returncode == 1 and out == ""
    assert err.splitlines() == ["적용하지 않음. limit_req 하한 확인 응답을 읽지 못함."]


def test_a_platform_that_does_not_answer_in_time_refuses_the_reload_and_a_late_answer_finds_no_reader(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path, wait=1)
    out, err = reload.communicate(timeout=20)

    assert reload.returncode == 1 and out == ""
    assert err.splitlines() == ["적용하지 않음. limit_req 하한 확인 응답 없음."]
    assert crs.reload_asked(local, config) is None
    with pytest.raises(crs.WafUnreadable):
        crs.answer_floor(local, config, SHA, ["pass"])
    assert not Path(config.answers).exists(), "a late answer creates no file where the next request's pipe goes"


def test_the_waf_wrapper_asks_only_after_the_measurement_check_and_before_nginx_tests_the_files():
    wrapper = NGINX.read_text()
    reload = wrapper[wrapper.index("trap handed_back EXIT"):]

    assert (reload.index("refuse_measured $(for file") < reload.index('limited "$staged"; then')
            < reload.index('"$NGINX" -t') < reload.index('"$NGINX" -s reload'))
    assert reload.index("exec 9>>\"$SNAPSHOT.lock\"") > reload.index('"$NGINX" -s reload'), (
        "the snapshot readers' lock is taken only to swap the snapshot, never while the platform tests")


def test_the_ids_wrapper_prints_only_suricatasc_s_reply_and_asks_the_platform_nothing():
    wrapper = SURICATASC.read_text()

    assert wrapper.rstrip().endswith('mv "$staged" "$SNAPSHOT"\nlogger -t cr_notice ids-reload || true'), (
        "user 2026-12-06: IDS reload warning 다 뺌; the one line after the snapshot tells the platform")
    for gone in ("REQUEST", "RESULT", "warned", "정상 요청", "테스트"):
        assert gone not in wrapper, gone


@pytest.mark.parametrize("text", ["bots/tools.py", "bots/README.md", "bots/prompts/defender.md"])
def test_the_bot_texts_say_a_reload_shows_nothing_but_the_floor(text):
    said = " ".join((ROOT / text).read_text().split())

    assert "below the round's floor" in said
    for gone in ("checked unless", "warns which", "a normal customer's address is denied", "four minutes"):
        assert gone not in said, gone


COUNT_WORDS = {"four": 4, "five": 5, "six": 6, "seven": 7}


def openstack_analyst_account() -> str:
    text = (ROOT / "docs/OPENSTACK.md").read_text(encoding="utf-8")
    start = text.index("**The `analyst` account** (`deploy/roles/waf/analyst.sh`)")
    return " ".join(text[start:text.index("**After the bakes**", start)].split())


def test_openstack_s_analyst_account_writes_the_files_the_wrapper_copies():
    said = openstack_analyst_account()
    counted = re.findall(r"(\w+) (?:defence )?files", said)
    span = re.search(r"write the \w+ defence files(.*?)in place or with", said)[1]
    named = set(re.findall(r"[\w-]+\.conf|REQUEST-\d+|RESPONSE-\d+", span))
    copied = assignments(NGINX, "DEFENCE_FILES")

    assert all(Path(path).name in copied for path in WafConfig().files)
    assert {word: COUNT_WORDS[word] for word in counted if word in COUNT_WORDS} == {
        word: len(WafConfig().files) for word in counted if word in COUNT_WORDS}
    assert named == {re.sub(r"-EXCLUSION.*", "", Path(path).name) for path in WafConfig().files}, span


def test_openstack_s_analyst_account_says_a_reload_asks_the_platform_only_for_the_limit_req_floor():
    said = openstack_analyst_account()

    assert 'if ! listed "$sha" && limited "$staged"; then' in NGINX.read_text()
    assert "rule test" not in said and "`limit_req` floor" in said
