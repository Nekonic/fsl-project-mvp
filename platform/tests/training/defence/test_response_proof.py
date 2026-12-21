from django.utils import timezone

from tests.training.defence.conftest import rule_test
from training.models import Action, RuleTest

HTTP = "/etc/nginx/defence/http.conf"
DENY = "deny 203.0.113.9;\n"
FREE = {"method": "POST", "path": "/search/", "host": "w1.range.fsl.aps.or.kr", "status": 200, "query": {"q": "' or 2=2--"},
        "headers": {"Content-Type": "text/plain"}, "body": "x=1"}


def sent(found, player, marker, kind, **fields):
    now = timezone.now()
    return Action.objects.create(round=found, player=player, kind=kind, marker=marker, correlation="marker",
                                 source_ip="198.51.100.7", started=now, ended=now, **fields)


def test_a_waf_test_replays_the_round_s_benign_recordings_and_no_attack_request(w1_round, defender, cyber_range):
    sent(w1_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)
    sent(w1_round, defender, "m-free", "request", meta=FREE)

    shown = rule_test(w1_round, "waf", {HTTP: DENY})

    replayed = list(cyber_range.gateway.probes)
    assert replayed and all(probe.get("body") != "x=1" for probe in replayed)
    assert not any(str(probe.get("marker", "")).startswith("replay-") for probe in replayed)
    assert "actions" not in RuleTest.objects.filter(round=w1_round).latest("id").result
    assert shown["failed_benign"] == [], (
        "user-orders #242: the replay of attack requests for the response mark is gone; the replay of the benign "
        "recordings that counts mistakes stays")
