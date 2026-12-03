from tests.training.defence.test_apply import EXCLUDE_Q, EXCLUSIONS, applied_after_a_test, url

OWN_SITE = "/etc/nginx/defence/board.com.conf"
OTHER_SITE = "/etc/nginx/defence/corp.com.conf"


def test_the_waf_pane_lists_the_round_s_own_site_file_and_not_the_other_wargame_s(as_defender, board_round,
                                                                                cyber_range):
    shown = [one["path"] for one in as_defender.get(url(board_round, "waf/")).json()["files"]]

    assert OWN_SITE in shown and EXCLUSIONS in shown
    assert OTHER_SITE not in shown, "review r29 A4: the corp round's WAF list held board.com.conf"


def test_a_kept_waf_version_lists_only_the_round_s_files(as_defender, board_round, cyber_range):
    applied_after_a_test(as_defender, board_round, {EXCLUSIONS: EXCLUDE_Q}, 0)

    stored = [one["path"] for one in as_defender.get(url(board_round, "waf/versions/1/")).json()["files"]]

    assert OWN_SITE in stored and OTHER_SITE not in stored
