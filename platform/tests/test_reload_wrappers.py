import os
import signal
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest

from cr.config import SensorConfig, WafConfig
from sandbox import crs, suricata
from sandbox.runner import Ran
from tests.shimmed import Host

ROLES = Path(__file__).resolve().parents[2] / "deploy/roles"
NGINX = (ROLES / "waf/nginx").read_text().replace("WAIT=60", "WAIT=5")
SURICATASC = (ROLES / "infra/suricatasc").read_text()
WAF, SENSOR = WafConfig(), SensorConfig(name="cr-ids")
_, EXCLUSIONS, _, HTTP, SERVER = WAF.files
FIRST = {path: f"# {path}\n" for path in WAF.files}
LIMITED = "limit_req_zone $binary_remote_addr zone=perip:10m rate=60r/m;\n"
RULE = 'alert http any any -> any any (msg:"SQL"; content:"union"; sid:1;)\n'

REAL_NGINX = """
files() { find "$ROOT/etc/nginx" -name '*.conf' | sort | xargs "$@"; }
case "$*" in
  -t|-T) files cat > /dev/null; [ ! -e "$ROOT/broken" ] || { echo 'nginx: [emerg] unknown directive "den"' >&2; exit 1; };;
  "-s reload") rm -rf "$ROOT/loaded"; mkdir "$ROOT/loaded"; files cp --parents -t "$ROOT/loaded"
    files stat -c %a > "$ROOT/modes"; kill -HUP "$(cat "$ROOT/run/nginx.pid")";;
  *) echo "nginx $*";;
esac"""
SWAPPED = """
[ ! -e "$ROOT/swap" ] || case "$1" in */server.conf.*) ln -sf "$ROOT/shadow" "${1%.XXXXXX}";; esac
exec /usr/bin/mktemp "$@" """


def held(folder: Path) -> dict[str, str]:
    return {f"/{path.relative_to(folder)}": path.read_text() for path in sorted(folder.rglob("*"))
            if path.is_file() and path.name != "at"}


class Waf(Host):
    def __init__(self, root: Path):
        super().__init__(root, chown='echo "chown $*" >> "$ROOT/log"', logger='echo "told $3" >> "$ROOT/log"',
                         mktemp=SWAPPED)
        self.command("usr/sbin/nginx", REAL_NGINX)
        self.at("var/lib/cr-reloaded").mkdir(parents=True)
        self.write("shadow", "root:hash\n")
        self.config = replace(WAF, files=tuple(str(self.at(path)) for path in WAF.files), **{
            name: str(self.at(getattr(WAF, name))) for name in ("passed", "asked", "answers")})
        self.master = subprocess.Popen(
            ["env", "--default-signal=HUP", "sh", "-c", 'trap "sleep 60 &" HUP; sleep 60 & while :; do wait; done'],
            start_new_session=True)
        self.write("run/nginx.pid", str(self.master.pid))
        self.lay(FIRST)

    def lay(self, files: dict[str, str]) -> None:
        for path, text in files.items():
            self.write(path, text).chmod(0o664)

    def on_the_waf(self, argv, stdin=None, timeout=60.0) -> Ran:
        ran = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout)
        return Ran(ran.returncode, ran.stdout + ran.stderr)

    def here(self, files: dict[str, str]) -> dict[str, str]:
        return {str(self.at(path)): text for path, text in files.items()}

    def loaded(self) -> tuple[dict[str, str], dict[str, str]]:
        return held(self.at("loaded")), held(self.at(WAF.snapshot))

    def told(self) -> list[str]:
        return [line.removeprefix("told ") for line in self.log() if line.startswith("told ")]


@pytest.fixture
def waf(tmp_path):
    running = Waf(tmp_path)
    yield running
    os.killpg(running.master.pid, signal.SIGKILL)
    running.master.wait()


def test_a_reload_loads_copies_the_analyst_cannot_write_and_keeps_them_as_the_snapshot_the_platform_reads(waf):
    for files in (FIRST, {**FIRST, SERVER: "deny 203.0.113.9;\n"}):
        waf.lay(files)

        ran = waf.run(NGINX, "-s", "reload")

        assert (ran.returncode, ran.stdout, ran.stderr) == (0, "", "")
        assert waf.loaded() == (waf.here(files), waf.here(files))
        assert set(waf.at("modes").read_text().split()) == {"644"}
        assert abs(float((waf.at(WAF.snapshot) / "at").read_text()) - time.time()) < 60
        assert {oct(waf.at(path).stat().st_mode & 0o777) for path in WAF.files} == {"0o664"}
        assert set(waf.log()[-5:]) == {f"chown analyst:analyst {waf.at(path)}" for path in WAF.files}
    assert waf.told() == ["waf-reload"] * 2
    assert not [path.name for path in waf.at("var/lib/cr-reloaded").iterdir() if ".new" in path.name]


@pytest.mark.parametrize("fault, said", [
    ("logging", "적용하지 않음. 플랫폼 로그 설정을 바꾸거나"),
    ("syntax", 'nginx: [emerg] unknown directive "den"'),
    ("link", "적용하지 않음. 일반 파일이 아닌 방어 파일이 있음"),
])
def test_a_reload_that_is_refused_loads_nothing_and_keeps_the_last_snapshot(waf, fault, said):
    waf.run(NGINX, "-s", "reload")
    before = waf.loaded()
    waf.lay({HTTP: "access_log off;\n" if fault == "logging" else "den all;\n"})
    if fault == "syntax":
        waf.write("broken")
    if fault == "link":
        waf.at(SERVER).unlink()
        waf.at(SERVER).symlink_to(waf.at("shadow"))

    ran = waf.run(NGINX, "-s", "reload")

    assert ran.returncode == 1 and said in ran.stderr and "root:hash" not in ran.stdout + ran.stderr
    assert waf.loaded() == before and waf.told() == ["waf-reload"]
    assert waf.at(HTTP).stat().st_mode & 0o777 == 0o664


def test_a_reload_refused_for_the_platform_s_logging_names_each_file_that_holds_it_and_no_other(waf):
    waf.lay({EXCLUSIONS: "SecRuleEngine On\n", HTTP: "access_log off;\n",
             SERVER: "modsecurity_rules_file /etc/nginx/modsecurity/modsecurity.conf;\n"})

    said = waf.run(NGINX, "-s", "reload").stderr.splitlines()

    assert said[1:] == [f"  {waf.at(path)}" for path in (HTTP, SERVER)]


def test_a_defence_file_swapped_for_a_link_during_the_reload_is_replaced_and_never_written_through(waf):
    waf.write("swap")

    assert waf.run(NGINX, "-s", "reload").returncode == 0

    assert waf.at("shadow").read_text() == "root:hash\n"
    assert not waf.at(SERVER).is_symlink() and waf.loaded()[0] == waf.here(FIRST)


def test_a_bare_test_checks_the_same_files_and_leaves_what_runs_alone(waf):
    waf.run(NGINX, "-s", "reload")
    before = waf.loaded()
    waf.lay({SERVER: "deny 203.0.113.9;\n"})

    assert waf.run(NGINX, "-t").returncode == 0
    waf.write("broken")
    assert waf.run(NGINX, "-T").returncode == 1
    assert waf.loaded() == before and waf.told() == ["waf-reload"]
    assert waf.run(NGINX, "-V").stdout == "nginx -V\n"


GUARDED = sorted(crs.NGINX_MEASUREMENT | crs.NGINX_LOADING)


@pytest.mark.parametrize("text, refused", [
    *((form.format(name), True) for name, form in zip(GUARDED, [
        "{} /tmp/x;\n", '"{}" /tmp/x;\n', "'{}' /tmp/x;\n", 'add_header X-A "#"; {} /tmp/x;\n',
        "add_header X-A 'a;b'; \"{}\" /tmp/x;\n"] * len(GUARDED))),
    ("location / { error_log /dev/null; }\n", True),
    ('default_type ${{"x;\naccess_log off;\n#"\n', True),
    ('add_header X a\\ "x;\naccess_log off;\n# "\n', True),
    ("SecAuditEngine Off\n", True),
    ('SecRule ARGS "@rx #" "id:1,ctl:auditEngine=Off"\n', True),
    ('SecRule ARGS "@rx x" "id:1,\\\n#ctl:auditEngine=Off"\n', True),
    ("SecRuleEngine On\rInclude /tmp/x.conf\n", True),
    ("modsecurity_rules 'Include /tmp/x.conf';\n", True),
    ('modsecurity_rules "SecRuleEngine On\\nSecAuditEngine Off";\n', True),
    ("deny 203.0.113.9; # access_log off\n"
     'add_header X-A "include";\n'
     "access_logging on;\n"
     "default_type x}include;\n"
     "modsecurity_rules 'SecRuleEngine On';\n"
     '#SecAction \\\n#  "id:900000,ctl:auditEngine=Off"\n', False),
])
def test_the_waf_shell_refuses_a_change_of_the_platform_s_logging_exactly_where_the_console_does(waf, text, refused):
    waf.lay({SERVER: text})

    assert bool(crs.measurement_in(SERVER, text)) is refused
    assert (waf.run(NGINX, "-t").returncode == 1) is refused


@pytest.mark.parametrize("flood, refused", [
    pytest.param("'\"" * 100_000, False, id="quotes"),
    pytest.param("\\\n" * 100_000, False, id="continued lines"),
    pytest.param("${" * 100_000, False, id="variables"),
    pytest.param("a" * 200_000, False, id="one word"),
    pytest.param('modsecurity_rules "' + "a\\n" * 66_000 + '";\n', False, id="inline escapes"),
    pytest.param('add_header X "#"; ' * 11_000 + "access_log off;\n", True, id="quoted hashes"),
])
def test_a_defence_file_of_200_kb_is_read_within_seconds(waf, flood, refused):
    waf.lay({SERVER: flood})
    began = time.monotonic()

    assert (waf.run(NGINX, "-t").returncode == 1) is refused
    assert time.monotonic() - began < 5


@pytest.mark.parametrize("files, asks", [
    ({HTTP: LIMITED}, True),
    ({HTTP: "limit_req_zone $binary_remote_addr\n    zone=perip:10m rate=120r/m;\n"}, True),
    ({SERVER: 'location / {\n    "limit_req" zone=slow;\n}\n'}, True),
    ({HTTP: "limit_conn_zone $binary_remote_addr zone=held:10m;\n"}, False),
    ({HTTP: "# limit_req zone=perip;\n"}, False),
    ({SERVER: 'add_header X-Note "limit_req";\n'}, False),
])
def test_a_reload_asks_the_platform_only_about_a_rate_limit_and_goes_nowhere_without_an_answer(waf, files, asks):
    waf.lay(files)

    ran = waf.run(NGINX.replace("WAIT=5", "WAIT=0.3"), "-s", "reload")

    assert waf.told() == (["waf-floor"] if asks else ["waf-reload"])
    assert (ran.returncode, ran.stderr) == ((1, "적용하지 않음. limit_req 하한 확인 응답 없음.\n") if asks else (0, ""))
    with pytest.raises(crs.WafUnreadable):
        crs.answer_floor(waf.on_the_waf, waf.config, "a" * 64, ["pass"])


@pytest.mark.parametrize("answer, said", [
    (["pass"], None),
    (["floor", "least 90 4", "limit perip 60 0"],
     ["적용하지 않음. limit_req 하한보다 낮음.", "  하한 rate=90r/m burst=4", "  zone=perip rate=60r/m burst=0"]),
    (["too_large", "most 200000", f"file {HTTP}"], ["적용하지 않음. 200000자보다 긴 방어 파일이 있음.", f"  {HTTP}"]),
    ("another reload's", ["적용하지 않음. limit_req 하한 확인 응답을 읽지 못함."]),
])
def test_a_rate_limit_goes_live_only_on_the_platform_s_pass_and_a_refusal_names_the_floor(waf, answer, said):
    files = {**FIRST, HTTP: LIMITED}
    waf.lay(files)
    reload = waf.start(NGINX, "-s", "reload")
    until = time.monotonic() + 10
    while not (asked := crs.reload_asked(waf.on_the_waf, waf.config)):
        assert time.monotonic() < until
        time.sleep(0.02)

    assert asked == crs.loaded_sha(waf.here(files), waf.config)
    ours = isinstance(answer, list)
    crs.answer_floor(waf.on_the_waf, waf.config, asked if ours else "b" * 64, answer if ours else ["pass"])
    _, err = reload.communicate(timeout=20)

    assert (reload.returncode, err.splitlines()) == ((1, said) if said else (0, []))
    assert waf.at("loaded").exists() is (said is None)


def test_files_the_platform_passed_before_go_live_without_being_asked_about(waf):
    waf.lay({HTTP: LIMITED})
    crs.permit(waf.on_the_waf, waf.config, crs.loaded_sha(waf.here({**FIRST, HTTP: LIMITED}), waf.config))

    assert waf.run(NGINX, "-s", "reload").returncode == 0
    assert waf.told() == ["waf-reload"]


@pytest.fixture
def ids(tmp_path):
    host = Host(tmp_path, docker='cp "$ROOT/var/lib/suricata/rules/local.rules" "$ROOT/loaded"; cat "$ROOT/reply"',
                logger='echo "told $3" >> "$ROOT/log"', setfacl='echo "setfacl $*" >> "$ROOT/log"',
                install='shift 6; exec /usr/bin/install -m 0644 "$@"')
    host.write("reply", '{"message": "done", "return": "OK"}\n')
    host.write(SENSOR.rules, RULE)
    host.at("var/lib/cr-reloaded").mkdir(parents=True)
    return host


def test_an_ids_reload_keeps_the_rules_it_loaded_as_the_snapshot_and_hands_the_file_back(ids):
    for rules in (RULE, RULE.replace("sid:1", "sid:2")):
        ids.write(SENSOR.rules, rules)

        ran = ids.run(SURICATASC, "-c", "reload-rules")

        assert (ran.returncode, ran.stdout) == (0, '{"message": "done", "return": "OK"}\n')
        assert ids.at("loaded").read_text() == rules and held(ids.at(SENSOR.snapshot)) == {str(ids.at(SENSOR.rules)): rules}
    assert ids.log() == ["told ids-reload", f"setfacl -m u:analyst:rw {ids.at(SENSOR.rules)}"] * 2


def test_an_ids_reload_the_sensor_refuses_keeps_the_last_snapshot(ids):
    ids.run(SURICATASC, "-c", "reload-rules")
    ids.write("reply", '{"message": "no rules loaded", "return": "NOK"}\n')
    ids.write(SENSOR.rules, "alert nonsense\n")

    assert ids.run(SURICATASC, "-c", "reload-rules").returncode == 1

    assert held(ids.at(SENSOR.snapshot)) == {str(ids.at(SENSOR.rules)): RULE}
    assert ids.log().count("told ids-reload") == 1 and ids.log()[-1].startswith("setfacl")


@pytest.mark.parametrize("rule, refused", [
    ('alert http any any -> any any (msg:"x"; config: logging disable, tx, rule; sid:1;)\n', True),
    ('alert http any any -> any any (msg:"x"; sid:2; \\\n  config:LOGGING disable, flow, rule;)\n', True),
    ('# alert http any any -> any any (msg:"x"; config: logging disable, tx, rule; sid:3;)\n', False),
    ('alert http any any -> any any (msg:"config: logging"; sid:4;)\n', False),
])
def test_the_ids_shell_refuses_a_rule_that_stops_the_sensor_s_log_exactly_where_the_console_does(ids, rule, refused):
    ids.write(SENSOR.rules, rule)

    assert bool(suricata.refusals(rule)) is refused
    assert (ids.run(SURICATASC, "-c", "reload-rules").returncode == 1) is refused
    assert ids.at("loaded").exists() is not refused
