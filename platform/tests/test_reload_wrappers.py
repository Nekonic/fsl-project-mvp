import re
import subprocess
import threading
import time
from pathlib import Path

import pytest

from cr.config import WafConfig
from sandbox import crs
from sandbox.runner import Ran

ROOT = Path(__file__).resolve().parents[2]
NGINX = ROOT / "deploy/roles/waf/nginx"
SURICATASC = ROOT / "deploy/roles/infra/suricatasc"
SETUP, EXCLUSIONS, AFTER, HTTP, BOARD, CORP = WafConfig().files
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


def blocking(root: Path, started: str | None = None) -> bool:
    mark = root / "waf.started"
    if started is not None:
        mark.write_text(started + "\n")
    script = (assignments(NGINX, "CRS", "ENGINE_FILES", "SITE_FILES", "CANNOT_REFUSE")
              + f"STARTED={mark}\n"
              + functions(NGINX, "engine_text", "engine_on", "site_directives", "sites_cannot_refuse", "sites_sha",
                          "sites_as_started", "blocking") + 'blocking "$1"')
    return subprocess.run(["sh", "-c", script, "sh", str(root)], capture_output=True).returncode == 0


def sites_sha(root: Path) -> str:
    script = assignments(NGINX, "SITE_FILES") + functions(NGINX, "sites_sha") + 'sites_sha "$1"'
    return subprocess.run(["sh", "-c", script, "sh", str(root)], capture_output=True, text=True,
                          check=True).stdout.strip()


DETECTION_ONLY = {SETUP: "SecRuleEngine DetectionOnly\n"}


@pytest.mark.parametrize(("files", "blocks"), [
    ({SETUP: "SecRuleEngine On\n"}, True),
    (DETECTION_ONLY, False),
    ({}, True),
    ({SETUP: "SecRuleEngine DetectionOnly\n", AFTER: "SecRuleEngine On\n"}, True),
    ({SETUP: "SecRuleEngine On\n", EXCLUSIONS: "SecRuleEngine DetectionOnly\n"}, False),
    ({**DETECTION_ONLY, EXCLUSIONS: 'SecRule REMOTE_ADDR "@ipMatch 73.0.0.12" "id:1001,phase:1,deny"\n'}, False),
    ({**DETECTION_ONLY, EXCLUSIONS: 'SecRule ARGS "@rx x" "id:1002,phase:1,ctl:ruleEngine=On,deny"\n'}, True),
    ({**DETECTION_ONLY, HTTP: "deny 203.0.113.9;\n"}, True),
    ({**DETECTION_ONLY, BOARD: "location /wp-admin/ {\n    deny all;\n}\n"}, True),
    ({**DETECTION_ONLY, HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=120r/m;\n"}, False),
    ({**DETECTION_ONLY, HTTP: "limit_req_zone $binary_remote_addr\n    zone=perip:10m rate=120r/m;\n"}, False),
    ({**DETECTION_ONLY, HTTP: "limit_conn_zone $binary_remote_addr zone=held:10m;\n"}, False),
    ({**DETECTION_ONLY, BOARD: "limit_req zone=perip burst=5;\n"}, True),
    ({**DETECTION_ONLY, BOARD: "if ($http_user_agent ~ sqlmap) { return 403; }\n"}, True),
    ({**DETECTION_ONLY, HTTP: "# deny 203.0.113.9;\n"}, False),
    ({**DETECTION_ONLY, HTTP: "allow 203.0.113.9;\n"}, False),
    ({**DETECTION_ONLY, BOARD: 'add_header X-Frame-Options "DENY" always;\n'}, False),
    ({**DETECTION_ONLY, BOARD: 'add_header X-Note "#"; deny all;\n'}, True),
    ({**DETECTION_ONLY, BOARD: "allow 10.0.0.1; deny all;\n"}, True),
    ({**DETECTION_ONLY, BOARD: "modsecurity_rules 'SecRuleEngine On';\n"}, True),
    ({**DETECTION_ONLY, BOARD: "location /wp-admin/ {\n    auth_basic \"admin\";\n}\n"}, True),
    ({**DETECTION_ONLY, BOARD: "client_max_body_size 1k;\n"}, True),
    ({**DETECTION_ONLY, CORP: "auth_request /check;\n"}, True),
    ({**DETECTION_ONLY, BOARD: "rewrite ^/(.*)$ /nowhere/$1 last;\n"}, True),
    ({**DETECTION_ONLY, BOARD: "location / {\n    proxy_pass http://127.0.0.1:9;\n}\n"}, True),
    ({**DETECTION_ONLY, BOARD: "location /search/ {\n    try_files $uri =404;\n}\n"}, True),
    ({**DETECTION_ONLY, BOARD: "location /static/ {\n}\n"}, True),
    ({**DETECTION_ONLY, BOARD: "error_page 502 =403 /x;\n"}, True),
    ({**DETECTION_ONLY, BOARD: "'deny' all;\n"}, True),
])
def test_a_reload_asks_the_platform_unless_no_site_directive_can_refuse_and_the_engine_only_detects(
        tmp_path, files, blocks):
    assert blocking(laid_out(tmp_path, files)) is blocks, (
        "user 2026-12-06: 차단모드로 했으면 무조건 검사하고 아니면 굳이 검사 필요없잖아")


def test_site_files_as_the_round_started_skip_the_check_while_the_engine_only_detects(tmp_path):
    started = {**DETECTION_ONLY, BOARD: "deny 203.0.113.9;\n"}
    sha = sites_sha(laid_out(tmp_path, started))

    assert blocking(laid_out(tmp_path, started), started=sha) is False
    assert blocking(laid_out(tmp_path, {**started, EXCLUSIONS: "SecRuleRemoveById 942100\n"}), started=sha) is False
    assert blocking(laid_out(tmp_path, {**started, BOARD: "deny 203.0.113.10;\n"}), started=sha) is True
    assert blocking(laid_out(tmp_path, {**started, SETUP: "SecRuleEngine On\n"}), started=sha) is True


def test_the_platform_s_own_reload_marks_the_site_files_it_started_the_round_with():
    wrapper = NGINX.read_text()
    reload = wrapper[wrapper.index("trap handed_back EXIT"):]

    assert 'if listed "$sha"; then\n  started=$(sites_sha "$staged")\nelif blocking "$staged"; then\n  checked "$sha"\nfi' in reload
    assert reload.index('"$NGINX" -s reload') < reload.index('printf \'%s\\n\' "$started" > "$STARTED"')


ENGINE_AS_MODSECURITY_READS_IT = [
    {SETUP: "SecRuleEngine DetectionOnly\nSecRuleEngine On # blocking\n"},
    {SETUP: "SecRuleEngine DetectionOnly\nSecRuleEngine On#blocking\n"},
    {SETUP: "SecRuleEngine DetectionOnly\nSecRuleEngine \\\n On\n"},
    {SETUP: "SecRuleEngine DetectionOnly\n# note \\\nSecRuleEngine On\n"},
    {**DETECTION_ONLY, AFTER: '# note \\\nSecRule ARGS "@rx x" "id:3,ctl:ruleEngine=On"\n'},
]


@pytest.mark.parametrize("files", ENGINE_AS_MODSECURITY_READS_IT)
def test_an_engine_line_modsecurity_reads_as_on_asks_the_platform(tmp_path, files):
    assert blocking(laid_out(tmp_path, files)) is True, (
        "libmodsecurity 3.0.17 blocks with a trailing comment, a continued line, and a comment ending in a backslash "
        "that continues nothing")


@pytest.mark.parametrize("files", [{SETUP: "SecRuleEngine On\n"}, DETECTION_ONLY, {},
                                   {**DETECTION_ONLY, AFTER: 'SecRule ARGS "@rx x" "id:3,ctl:ruleEngine=On"\n'},
                                   {SETUP: "SecRuleEngine On\nSecRuleEngine DetectionOnly # quiet\n"},
                                   *ENGINE_AS_MODSECURITY_READS_IT])
def test_the_wrapper_reads_the_rule_engine_as_the_platform_does(tmp_path, files):
    root = laid_out(tmp_path, files)
    script = (assignments(NGINX, "CRS", "ENGINE_FILES") + functions(NGINX, "engine_text", "engine_on") + 'engine_on "$1"')

    on = subprocess.run(["sh", "-c", script, "sh", str(root)], capture_output=True).returncode == 0

    assert on is crs.engine_refuses({path: files.get(path, "") for path in WafConfig().files})


def local(argv, stdin=None, timeout=60.0) -> Ran:
    ran = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
    return Ran(ran.returncode, ran.stdout + ran.stderr)


def at(tmp_path: Path) -> WafConfig:
    return WafConfig(asked=str(tmp_path / "waf.request"), claimed=str(tmp_path / "waf.claimed"),
                     answered=str(tmp_path / "waf.result"))


def waiting(tmp_path: Path, wait: int = 20, grace: int = 5) -> subprocess.Popen:
    config = at(tmp_path)
    script = (f"REQUEST={config.asked}\nCLAIMED={config.claimed}\nRESULT={config.answered}\n"
              f"WAIT={wait}\nGRACE={grace}\nSHOWN=5\n"
              + functions(NGINX, "told", "indented", "shown", "checked") + 'checked "$1"; echo reloading')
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
    assert crs.claimed(local, config, SHA)
    crs.answer(local, config, SHA, ["pass"])
    out, err = reload.communicate(timeout=10)

    assert reload.returncode == 0 and out == "reloading\n"
    assert err == "정상 요청으로 검사 중\n"
    assert not Path(config.claimed).exists()


def test_a_reload_that_refuses_normal_requests_shows_them_and_the_mistakes_and_does_not_reload(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path)

    assert asked(config) == SHA and crs.claimed(local, config, SHA)
    crs.answer(local, config, SHA, ["fail", "request GET board.com /search/?q=hello", "denied 73.0.0.11",
                                    "mistakes 1 3"])
    out, err = reload.communicate(timeout=10)

    assert reload.returncode == 1 and out == ""
    assert err.splitlines()[1:] == ["적용하지 않음. 정상 요청을 막음.", "  GET board.com /search/?q=hello",
                                    "적용하지 않음. 정상 고객 IP를 deny함.", "  73.0.0.11", "실수 1/3"]


def test_a_limit_req_below_the_floor_is_refused_naming_the_floor(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path)

    assert asked(config) == SHA and crs.claimed(local, config, SHA)
    crs.answer(local, config, SHA, ["floor", "least 90 4", "limit perip 60 0"])
    _, err = reload.communicate(timeout=10)

    assert reload.returncode == 1
    assert err.splitlines()[1:] == ["적용하지 않음. limit_req 하한보다 낮음.", "  하한 rate=90r/m burst=4",
                                    "  zone=perip rate=60r/m burst=0"]
    assert "실수" not in err


def test_a_platform_that_does_not_answer_in_time_refuses_the_reload_and_cannot_count_it_later(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path, wait=1, grace=1)
    out, err = reload.communicate(timeout=20)

    assert reload.returncode == 1 and out == ""
    assert err.splitlines()[-1] == "적용하지 않음. 플랫폼 검사 응답 없음. 실수로 세지 않음."
    assert crs.reload_asked(local, config) is None
    assert crs.claimed(local, config, SHA) is False, "the platform counts a mistake only on a request it claimed"


def test_a_claimed_request_waits_its_grace_for_the_answer(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path, wait=1, grace=8)
    assert asked(config) == SHA and crs.claimed(local, config, SHA)
    answering = threading.Timer(1.5, crs.answer, args=(local, config, SHA, ["pass"]))
    answering.start()

    out, _ = reload.communicate(timeout=20)
    answering.join()

    assert reload.returncode == 0 and out == "reloading\n"


def ids_waiting(tmp_path: Path, wait: int = 20) -> subprocess.Popen:
    script = (f"REQUEST={tmp_path}/ids.request\nRESULT={tmp_path}/ids.result\nWAIT={wait}\nSHOWN=5\n"
              + functions(SURICATASC, "warned") + 'warned "$1"; echo done')
    return subprocess.Popen(["sh", "-c", script, "sh", SHA], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_an_ids_reload_warns_of_normal_requests_its_rules_alert_on_and_still_succeeds(tmp_path):
    from cr.config import SensorConfig
    from sandbox import suricata

    sensor = SensorConfig(name="cr-ids", asked=str(tmp_path / "ids.request"), answered=str(tmp_path / "ids.result"))
    reload = ids_waiting(tmp_path)
    for _ in range(100):
        if suricata.reload_asked(local, sensor):
            break
        time.sleep(0.05)

    suricata.answer(local, sensor, SHA, ["checked", "alerted GET board.com /search/?q=it%27s"])
    out, err = reload.communicate(timeout=10)

    assert reload.returncode == 0 and out == "done\n"
    assert err.splitlines() == ["정상 요청에 알림이 뜸.", "  GET board.com /search/?q=it%27s"]
    assert not (tmp_path / "ids.request").exists()


def test_an_ids_reload_with_no_answer_ends_quietly(tmp_path):
    reload = ids_waiting(tmp_path, wait=1)
    out, err = reload.communicate(timeout=10)

    assert reload.returncode == 0 and out == "done\n" and err == ""
    assert not (tmp_path / "ids.request").exists()


def test_the_waf_wrapper_asks_only_after_the_measurement_check_and_before_nginx_tests_the_files():
    wrapper = NGINX.read_text()
    reload = wrapper[wrapper.index("trap handed_back EXIT"):]

    assert (reload.index("refuse_measured $(for file") < reload.index('elif blocking "$staged"; then')
            < reload.index('"$NGINX" -t') < reload.index('"$NGINX" -s reload'))
    assert reload.index("exec 9>>\"$SNAPSHOT.lock\"") > reload.index('"$NGINX" -s reload'), (
        "the snapshot readers' lock is taken only to swap the snapshot, never while the platform tests")


def test_the_ids_wrapper_reloads_with_no_test_and_asks_for_the_warning_after_the_snapshot_is_kept():
    wrapper = SURICATASC.read_text()

    assert wrapper.index('mv "$staged" "$SNAPSHOT"') < wrapper.index('warned "$sha"')
    assert wrapper.index("exec 9>&-") < wrapper.index('warned "$sha"')
    assert "테스트" not in wrapper


@pytest.mark.parametrize("text", ["bots/tools.py", "bots/README.md", "bots/prompts/defender.md"])
def test_the_bot_texts_name_the_directives_a_reload_skips_the_check_for(text):
    skipped = re.search(r'^CANNOT_REFUSE="([^"]+)"$', NGINX.read_text(), re.M)[1].split("|")
    said = " ".join((ROOT / text).read_text().split())

    assert all(directive in said for directive in skipped)
    assert "the ones the round started with" in said
    assert "deny, limit_req, limit_conn, return" not in said.replace("`", "")
