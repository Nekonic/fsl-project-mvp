from datetime import timedelta

from django.utils import timezone

from sandbox import crs
from tests.training.defence.test_terminal_reload_check import (CUSTOMER, HTTP, OTHER_CUSTOMER, SERVER, SETUP,
                                                              back_in_time, logged, reloaded)
from training.defence import rules as service
from training.models import Mistake, Round


def test_a_customer_refused_after_the_round_ended_counts_nothing(board_round, defender, cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\ndeny {OTHER_CUSTOMER};\n")
    back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    Round.objects.filter(pk=board_round.pk).update(phase="ended", ended=timezone.now() - timedelta(minutes=3),
                                                   ending_since=timezone.now(), end_reason="time_limit")
    found = Round.objects.get(pk=board_round.pk)
    logged(es, "c1", CUSTOMER, 5)
    logged(es, "c2", OTHER_CUSTOMER, 2)

    assert service.count_mistakes(found) == [{"version": head.version, "addresses": [CUSTOMER], "left": 2}]
    assert [made.addresses for made in Mistake.objects.filter(round=board_round)] == [[CUSTOMER]]


def test_a_customer_answered_429_by_limit_req_under_a_defender_s_version_counts_one_mistake(board_round, defender,
                                                                                           cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.edited(SERVER, "limit_req zone=perip burst=4 nodelay;\n", reloaded=False)
    head = reloaded(board_round, cyber_range, HTTP, "limit_req_zone $binary_remote_addr zone=perip:10m rate=90r/m;\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "c1", CUSTOMER, 5, status=429, refused=False)

    assert service.count_mistakes(found) == [{"version": head.version, "addresses": [CUSTOMER], "left": 2}], (
        "CLAUDE.md: a 429 or 503 from limit_req is a customer refused")
    [made] = Mistake.objects.filter(round=board_round)
    assert (made.kind, made.version) == ("customer_refused", head.version)


def test_a_staff_posture_that_sets_secruleengine_on_keeps_it_on(board_round, cyber_range):
    turned_on = cyber_range.gateway.stock_setup + "SecRuleEngine On\n"
    board_round.snapshot["round"]["posture"] = {"name": "start", "suricata_rules": "", "waf_files": {SETUP: turned_on}}
    board_round.save()

    service.apply_posture(board_round)

    [first] = service.versions(board_round, "waf")
    assert (first.source, first.files[SETUP]) == ("setup", turned_on)
    assert crs.rule_engine(cyber_range.gateway.files) == "On", (
        "CLAUDE.md: every round's WAF starts in DetectionOnly, unless the staff posture sets SecRuleEngine itself")
