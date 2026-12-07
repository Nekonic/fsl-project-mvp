import re
from pathlib import Path

WAF_ROLE = Path(__file__).resolve().parents[2] / "deploy/roles/waf"
WAF_CONF = WAF_ROLE / "sites.conf"
SERVERS = re.findall(r"^server\s*\{.*?^\}", WAF_CONF.read_text(), flags=re.DOTALL | re.MULTILINE)


def test_the_waf_has_one_server_the_default_one_proxying_to_the_slot_s_one_upstream():
    [server] = SERVERS
    text = WAF_CONF.read_text()

    assert re.search(r"listen\s+80\s+default_server;", server), server
    assert re.search(r"include\s+/etc/nginx/slot/server_name\.conf;", server), server
    assert re.search(r"^include\s+/etc/nginx/slot/upstream\.conf;", text, re.M), "the upstream is the slot's"
    assert re.findall(r"proxy_pass\s+http://([\w-]+)", server) == ["site", "site"], server


def test_the_internal_path_answers_the_app_s_own_404_for_every_host():
    [server] = SERVERS

    assert re.search(r"location\s+/internal/\s*\{\s*proxy_pass\s+http://site/not-found/;", server), server


def test_a_request_crs_refuses_still_meets_the_defence_s_deny_so_nginx_logs_the_deny():
    [server] = SERVERS

    assert re.search(r"include\s+/etc/nginx/defence/server\.conf;", server)
    assert re.search(r"error_page\s+403\s*=\s*@refused;", server), server
    assert re.search(r"location\s+@refused\s*\{\s*try_files\s+\S+\s+=403;\s*\}", server), server


def test_slot_boot_writes_the_upstream_and_the_name_the_bake_left_placeholders_for():
    boot = (WAF_ROLE / "slot-boot").read_text()
    install = (WAF_ROLE / "install.sh").read_text()

    for written in ("upstream.conf", "server_name.conf"):
        assert f'"$SLOT_NGINX/{written}"' in boot and f'"$SLOT_NGINX/{written}"' in install, written
    assert '"$SITE_UPSTREAM"' in boot and '"$SITE"' in boot
