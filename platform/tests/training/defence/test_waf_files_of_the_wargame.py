from tests.training.defence.test_apply import EXCLUDE_Q, EXCLUSIONS, url
from training.defence import rules as service

SITE = "/etc/nginx/defence/server.conf"


def test_a_kept_waf_version_lists_the_one_site_file_of_the_range(as_defender, board_round, cyber_range):
    service.apply_waf(board_round, {EXCLUSIONS: EXCLUDE_Q}, 0)

    stored = [one["path"] for one in as_defender.get(url(board_round, "waf/versions/1/")).json()["files"]]

    assert SITE in stored and [path for path in stored if path.startswith("/etc/nginx/defence/")] == [
        "/etc/nginx/defence/http.conf", SITE], "review r29 A4: a round's WAF list holds no other site's file"
