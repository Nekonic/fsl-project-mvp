from datetime import timedelta

import pytest

from telemetry import events as log
from telemetry.events import Viewer
from testing.fakerange import BR, RU, US, US_CUSTOMERS
from tests.training.attack.conftest import EXCLUSIONS, HTTP, SERVER, SETUP, after_start, deny_spent
from training.attack import actions as service
from training.models import Origin

pytestmark = pytest.mark.django_db

DEFENCE_VIEW = Viewer(sides=frozenset({"defence"}))
LIMITS = ("limit_req_zone $binary_remote_addr zone=perip:10m rate=1r/m;\n"
          "server {{ location / {{ limit_req zone=perip burst=0; }} }}\n")


def spent(found) -> dict[str, tuple]:
    return {row.ip: (row.spent_at, row.spent_by) for row in Origin.objects.filter(round=found).exclude(spent_at=None)}


def test_a_deny_in_a_reloaded_version_spends_the_origin_it_covers_at_the_version_s_time(attack_round):
    at = after_start(attack_round, 30)

    assert service.spend_by_deny(attack_round, {HTTP: f"deny {RU};\n"}, at) == 1

    assert spent(attack_round) == {RU: (at, "deny")}, "owner 2026-12-13: reload 순간 (추천)"
    assert [(event["kind"], event["body"]) for event in log.after(attack_round.pk, 0, DEFENCE_VIEW).events] == [
        ("origin.refused", {"ip": RU, "by": "deny"})]


def test_a_deny_of_a_whole_subnet_spends_every_open_origin_inside_it(attack_round):
    assert service.spend_by_deny(attack_round, {SERVER: "deny all;\n"}, after_start(attack_round)) == 3

    assert set(spent(attack_round)) == {RU, US, BR}


def test_a_modsecurity_ip_match_a_rate_limit_and_a_location_deny_spend_nothing(attack_round):
    ip_match = f'SecRule REMOTE_ADDR "@ipMatch {RU}" "id:1001,phase:1,deny"\n'

    assert service.spend_by_deny(attack_round, {SETUP: "SecRuleEngine On\n", EXCLUSIONS: ip_match},
                                 after_start(attack_round)) == 0
    assert service.spend_by_deny(attack_round, {HTTP: LIMITS.format()}, after_start(attack_round)) == 0
    assert service.spend_by_deny(attack_round, {SERVER: "location /admin/ {\n    deny all;\n}\n"},
                                 after_start(attack_round)) == 0
    assert spent(attack_round) == {}, "owner 2026-12-13: limit_req spends are dropped; #174: ModSecurity is no IP block"


def test_an_origin_spent_once_keeps_its_first_spend(attack_round):
    first = after_start(attack_round, 5)
    deny_spent(attack_round, RU, seconds=5)

    assert deny_spent(attack_round, RU, seconds=50) == 0

    assert spent(attack_round) == {RU: (first, "deny")}


def test_a_customer_denied_or_a_version_outside_the_round_costs_the_attacker_nothing(attack_round):
    assert service.spend_by_deny(attack_round, {HTTP: f"deny {US_CUSTOMERS[0]};\n"}, after_start(attack_round)) == 0
    assert service.spend_by_deny(attack_round, {HTTP: f"deny {RU};\n"},
                                 attack_round.started - timedelta(seconds=1)) == 0

    attack_round.phase = "ended"
    attack_round.save(update_fields=["phase"])
    assert service.spend_by_deny(attack_round, {HTTP: f"deny {RU};\n"}, after_start(attack_round)) == 0
    assert spent(attack_round) == {}
