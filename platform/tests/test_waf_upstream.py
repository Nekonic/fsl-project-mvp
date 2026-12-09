import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from cr.config import RANGE_TEMPLATE
from sandbox import declaration, stack_plan

ROOT = Path(__file__).resolve().parents[2]
WAF_ROLE = ROOT / "deploy/roles/waf"
IMAGE_ID = "5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11"
UPSTREAM = "10.30.128.59"
HTTPS_PROXY = ("proxy_pass https://site;\nproxy_ssl_verify off;\nproxy_ssl_server_name on;\n"
               "proxy_ssl_name $host;\n")
HTTP_PROXY = "proxy_pass http://site;\n"


def waf_env(tmp_path, port: int) -> dict[str, str]:
    (tmp_path / RANGE_TEMPLATE).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / RANGE_TEMPLATE, tmp_path / RANGE_TEMPLATE)
    (tmp_path / "wargames/w9").mkdir(parents=True)
    (tmp_path / "wargames/w9/wargame.yaml").write_text(yaml.safe_dump(
        {"id": "w9", "target_image": IMAGE_ID, "port": port}))
    declared = declaration.read(source=tmp_path)
    plan = stack_plan.plan(declared.definitions["w9"], 1, declared.origins, declared.default_origin, "10.31.0.2")
    written = next(entry["content"] for entry in yaml.safe_load(plan.node("cr-waf").user_data)["write_files"]
                   if entry["path"] == stack_plan.SLOT_ENV)
    return dict(line.split("=", 1) for line in shlex.split(written, posix=True))


@pytest.mark.parametrize(("port", "scheme"), [(443, "https"), (8443, "https"), (80, "http"), (8000, "http"),
                                              (3000, "http"), (5000, "http"), (8080, "http")])
def test_the_waf_is_told_to_reach_a_site_on_443_or_8443_over_https_and_any_other_over_http(tmp_path, port, scheme):
    env = waf_env(tmp_path, port)

    assert env["SITE_UPSTREAM"] == f"{UPSTREAM}:{port}"
    assert env["SITE_SCHEME"] == scheme


def booted(tmp_path, scheme: str | None) -> str:
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for command in ("ip", "rsyslogd", "systemctl"):
        (stubs / command).write_text("#!/bin/sh\nexit 0\n")
        (stubs / command).chmod(0o755)
    share, nginx, rsyslog = tmp_path / "share", tmp_path / "nginx-slot", tmp_path / "rsyslog.d"
    share.mkdir()
    rsyslog.mkdir()
    (share / "log-shipper.conf").write_text("@log_server@\n")
    env = tmp_path / "slot.env"
    values = {"GATEWAY": "10.30.0.1", "LOG_SERVER": "172.29.0.10", "SITE": "w9.range.example",
              "SITE_UPSTREAM": f"{UPSTREAM}:443", **({"SITE_SCHEME": scheme} if scheme else {})}
    env.write_text("".join(f"{name}={shlex.quote(value)}\n" for name, value in values.items()))
    script = (WAF_ROLE / "slot-boot").read_text()
    for real, fake in (("/usr/local/share/slot", share), ("/etc/nginx/slot", nginx), ("/etc/slot.env", env),
                       ("/etc/rsyslog.d", rsyslog)):
        assert real in script, real
        script = script.replace(real, str(fake))
    (tmp_path / "slot-boot").write_text(script)
    subprocess.run(["sh", str(tmp_path / "slot-boot")], check=True, capture_output=True, text=True,
                   env={"PATH": f"{stubs}:/usr/bin:/bin"})
    assert (nginx / "upstream.conf").read_text() == f"upstream site {{\n    server {UPSTREAM}:443;\n}}\n"
    return (nginx / "proxy.conf").read_text()


def test_slot_boot_proxies_over_https_without_verifying_the_site_s_certificate_when_told_https(tmp_path):
    assert booted(tmp_path, "https") == HTTPS_PROXY


@pytest.mark.parametrize("scheme", ["http", None])
def test_slot_boot_proxies_over_plain_http_otherwise(tmp_path, scheme):
    assert booted(tmp_path, scheme) == HTTP_PROXY


def test_every_request_the_waf_passes_on_goes_through_the_slot_s_proxy_file():
    sites = (WAF_ROLE / "sites.conf").read_text()
    [server] = re.findall(r"^server\s*\{.*?^\}", sites, flags=re.DOTALL | re.MULTILINE)

    assert "proxy_pass" not in sites
    assert re.findall(r"include\s+/etc/nginx/slot/proxy\.conf;", server) == ["include /etc/nginx/slot/proxy.conf;"]


def test_the_bake_leaves_a_plain_http_proxy_file_so_nginx_starts_before_any_slot():
    install = (WAF_ROLE / "install.sh").read_text()

    assert "printf 'proxy_pass http://site;\\n' > \"$SLOT_NGINX/proxy.conf\"" in install


def test_the_waf_has_one_server_the_default_one_in_front_of_the_slot_s_one_upstream():
    sites = (WAF_ROLE / "sites.conf").read_text()
    [server] = re.findall(r"^server\s*\{.*?^\}", sites, flags=re.DOTALL | re.MULTILINE)

    assert re.search(r"listen\s+80\s+default_server;", server), server
    assert re.search(r"include\s+/etc/nginx/slot/server_name\.conf;", server), server
    assert re.search(r"^include\s+/etc/nginx/slot/upstream\.conf;", sites, re.M), "the upstream is the slot's"
    assert "/internal/" not in sites


def test_a_request_crs_refuses_still_meets_the_defence_s_deny_so_nginx_logs_the_deny():
    sites = (WAF_ROLE / "sites.conf").read_text()
    [server] = re.findall(r"^server\s*\{.*?^\}", sites, flags=re.DOTALL | re.MULTILINE)

    assert re.search(r"include\s+/etc/nginx/defence/server\.conf;", server)
    assert re.search(r"error_page\s+403\s*=\s*@refused;", server), server
    assert re.search(r"location\s+@refused\s*\{\s*try_files\s+\S+\s+=403;\s*\}", server), server


def test_slot_boot_writes_the_upstream_the_name_and_the_proxy_the_bake_left_placeholders_for():
    boot = (WAF_ROLE / "slot-boot").read_text()
    install = (WAF_ROLE / "install.sh").read_text()

    for written in ("upstream.conf", "server_name.conf", "proxy.conf"):
        assert f'"$SLOT_NGINX/{written}"' in boot and f'"$SLOT_NGINX/{written}"' in install, written
    assert '"$SITE_UPSTREAM"' in boot and '"$SITE"' in boot
