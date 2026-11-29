import re
from pathlib import Path

import pytest

WAF_CONF = Path(__file__).resolve().parents[2] / "deploy/roles/waf/sites.conf"
SERVERS = re.findall(r"^server\s*\{.*?^\}", WAF_CONF.read_text(), flags=re.DOTALL | re.MULTILINE)
INTERNAL_ANSWER = {
    "board": r"location\s+/internal/\s*\{\s*proxy_pass\s+http://board:8000/not-found/;",
    "corp-wp": r"location\s+/internal/\s*\{\s*return\s+404;",
}


def upstream(server):
    return re.search(r"proxy_pass\s+https?://([\w-]+)", server)[1]


@pytest.mark.parametrize("server", SERVERS, ids=lambda server: re.search(r"server_name\s+(\S+);", server)[1])
def test_every_server_block_answers_internal_with_its_site_s_404(server):
    assert upstream(server) in INTERNAL_ANSWER, "a server block with no /internal/ rule"
    assert re.search(INTERNAL_ANSWER[upstream(server)], server), server


def test_the_waf_config_holds_a_board_and_a_corp_server_block():
    assert {upstream(server) for server in SERVERS} >= {"board", "corp-wp"}


@pytest.mark.parametrize("server", SERVERS, ids=lambda server: re.search(r"server_name\s+(\S+);", server)[1])
def test_a_request_crs_refuses_still_meets_the_defence_s_deny_so_nginx_logs_the_deny(server):
    assert re.search(r"include\s+/etc/nginx/defence/\S+\.conf;", server)
    assert re.search(r"error_page\s+403\s*=\s*@refused;", server), server
    assert re.search(r"location\s+@refused\s*\{\s*try_files\s+\S+\s+=403;\s*\}", server), server
