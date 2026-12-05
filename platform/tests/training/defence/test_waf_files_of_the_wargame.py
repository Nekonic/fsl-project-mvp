from tests.training.defence.test_apply import EXCLUDE_Q, EXCLUSIONS, url
from training.defence import rules as service

OWN_SITE = "/etc/nginx/defence/board.com.conf"
OTHER_SITE = "/etc/nginx/defence/corp.com.conf"


def test_a_kept_waf_version_lists_only_the_round_s_files(as_defender, board_round, cyber_range):
    service.apply_waf(board_round, {EXCLUSIONS: EXCLUDE_Q}, 0)

    stored = [one["path"] for one in as_defender.get(url(board_round, "waf/versions/1/")).json()["files"]]

    assert OWN_SITE in stored and OTHER_SITE not in stored, "review r29 A4: the corp round's WAF list held board.com.conf"
