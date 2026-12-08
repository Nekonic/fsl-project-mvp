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
    script = (assignments(NGINX, "SITE_FILES") + functions(NGINX, "site_directives", "limited") + 'limited "$1"')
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


def test_the_platform_s_own_reload_and_a_listed_sha_skip_the_ask():
    wrapper = NGINX.read_text()
    reload = wrapper[wrapper.index("trap handed_back EXIT"):]

    assert 'if ! listed "$sha" && limited "$staged"; then\n  checked "$sha"\nfi' in reload


def test_the_wrapper_prints_no_normal_request_no_mistake_and_no_checking_line():
    wrapper = NGINX.read_text()

    for gone in ("정상 요청", "실수", "검사 중\"", "deny함", "STARTED", "blocking"):
        assert gone not in wrapper, gone


def local(argv, stdin=None, timeout=60.0) -> Ran:
    ran = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
    return Ran(ran.returncode, ran.stdout + ran.stderr)


def at(tmp_path: Path) -> WafConfig:
    return WafConfig(asked=str(tmp_path / "waf.request"), claimed=str(tmp_path / "waf.claimed"),
                     answered=str(tmp_path / "waf.result"))


def waiting(tmp_path: Path, wait: int = 20, grace: int = 5) -> subprocess.Popen:
    config = at(tmp_path)
    script = (f"REQUEST={config.asked}\nCLAIMED={config.claimed}\nRESULT={config.answered}\n"
              f"WAIT={wait}\nGRACE={grace}\n"
              + functions(NGINX, "told", "shown", "checked") + 'checked "$1"; echo reloading')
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
    assert err == ""
    assert not Path(config.claimed).exists()


def test_a_limit_req_below_the_floor_is_refused_naming_the_floor(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path)

    assert asked(config) == SHA and crs.claimed(local, config, SHA)
    crs.answer(local, config, SHA, ["floor", "least 90 4", "limit perip 60 0"])
    _, err = reload.communicate(timeout=10)

    assert reload.returncode == 1
    assert err.splitlines() == ["적용하지 않음. limit_req 하한보다 낮음.", "  하한 rate=90r/m burst=4",
                                    "  zone=perip rate=60r/m burst=0"]
    assert "실수" not in err


def test_a_platform_that_does_not_answer_in_time_refuses_the_reload(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path, wait=1, grace=1)
    out, err = reload.communicate(timeout=20)

    assert reload.returncode == 1 and out == ""
    assert err.splitlines() == ["적용하지 않음. limit_req 하한 확인 응답 없음."]
    assert crs.reload_asked(local, config) is None
    assert crs.claimed(local, config, SHA) is False


def test_a_claimed_request_waits_its_grace_for_the_answer(tmp_path):
    config = at(tmp_path)
    reload = waiting(tmp_path, wait=1, grace=8)
    assert asked(config) == SHA and crs.claimed(local, config, SHA)
    answering = threading.Timer(1.5, crs.answer, args=(local, config, SHA, ["pass"]))
    answering.start()

    out, _ = reload.communicate(timeout=20)
    answering.join()

    assert reload.returncode == 0 and out == "reloading\n"


def test_the_waf_wrapper_asks_only_after_the_measurement_check_and_before_nginx_tests_the_files():
    wrapper = NGINX.read_text()
    reload = wrapper[wrapper.index("trap handed_back EXIT"):]

    assert (reload.index("refuse_measured $(for file") < reload.index('limited "$staged"; then')
            < reload.index('"$NGINX" -t') < reload.index('"$NGINX" -s reload'))
    assert reload.index("exec 9>>\"$SNAPSHOT.lock\"") > reload.index('"$NGINX" -s reload'), (
        "the snapshot readers' lock is taken only to swap the snapshot, never while the platform tests")


def test_the_ids_wrapper_prints_only_suricatasc_s_reply_and_asks_the_platform_nothing():
    wrapper = SURICATASC.read_text()

    assert wrapper.rstrip().endswith('mv "$staged" "$SNAPSHOT"'), "user 2026-12-06: IDS reload warning 다 뺌"
    for gone in ("REQUEST", "RESULT", "warned", "정상 요청", "테스트"):
        assert gone not in wrapper, gone


@pytest.mark.parametrize("text", ["bots/tools.py", "bots/README.md", "bots/prompts/defender.md"])
def test_the_bot_texts_say_a_reload_shows_nothing_but_the_floor(text):
    said = " ".join((ROOT / text).read_text().split())

    assert "below the round's floor" in said
    for gone in ("checked unless", "warns which", "a normal customer's address is denied", "four minutes"):
        assert gone not in said, gone
