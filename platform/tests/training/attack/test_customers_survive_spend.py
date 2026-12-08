import pytest

from cr import errors
from testing.fakerange import BR, BR_CUSTOMERS, RU, US, US_CUSTOMERS
from testing.fakes import FakeElastic
from tests import rounds
from tests.training.attack.conftest import (
    after_start,
    denied_line,
    error_document,
    spent_from_log,
)
from training.attack import actions as service
from training.attack import origins
from training.models import Origin

pytestmark = pytest.mark.django_db

CUSTOMERS = (*US_CUSTOMERS, *BR_CUSTOMERS)


@pytest.fixture
def spent_round(attack_round, learner, cloud):
    rounds.playing(attack_round, "attack", learner)
    es = FakeElastic()
    for n in range(3):
        worn = origins.wearing(attack_round)
        es.add(f"e{n}", error_document(after_start(attack_round, n + 1), denied_line(worn.ip)))
        spent_from_log(es, attack_round)
        following = origins.following_of(origins.rows(attack_round))
        if following is not None:
            origins.switch(attack_round, service.range_of(attack_round), worn, following.ip)
    cloud.customers.answer("cr.status=", "HTTP/1.1 200 OK\r\n\r\nwelcome\ncr.status=200\n")
    return attack_round


def test_every_attack_origin_is_spent_and_no_customer_address_ever_reaches_the_spent_set(spent_round, cloud):
    spent_at_edge = [one.text for one in cloud.edge.matching("edge spent")]

    assert not Origin.objects.filter(round=spent_round, spent_at=None).exists()
    assert len(spent_at_edge) == 2
    assert not any(customer in text for text in spent_at_edge for customer in CUSTOMERS)


def test_the_edge_holds_only_attack_origins_because_customers_send_from_the_infra_box(spent_round, cloud):
    origins.load_edge(spent_round, service.range_of(spent_round))

    loaded = cloud.edge.matching("nft -f -")[-1].stdin
    pool_line, spent_line = loaded.splitlines()[2:]
    assert all(address in pool_line for address in (RU, US, BR))
    left = [row.ip for row in Origin.objects.filter(round=spent_round).exclude(left_at=None)]
    worn = origins.worn_of(origins.rows(spent_round))
    assert len(left) == 2 and all(address in spent_line for address in left)
    assert worn.ip not in spent_line
    assert not any(customer in loaded for customer in CUSTOMERS)


def test_customers_keep_sending_after_every_attack_origin_is_spent(spent_round, cloud):
    sent = service.send_as_customer(spent_round, US_CUSTOMERS[0], "GET", "/", headers={"User-Agent": "Mozilla/5.0"})

    customer_send = cloud.customers.sent[-1]
    assert sent.status == 200 and sent.body == b"welcome" and sent.action is None
    assert customer_send.argv[:3] == ["sudo", "setpriv", "--reuid=cr-users"]
    assert f"--interface {US_CUSTOMERS[0]}" in customer_send.text
    assert f"X-Request-ID: {sent.marker}" in customer_send.text
    assert not cloud.box.matching(sent.marker)


def test_a_benign_case_fires_from_a_customer_address_after_the_spend(spent_round, cloud):

    fired = service.fire_benign(spent_round, "board-normal-search-with-apostrophe", BR_CUSTOMERS[0])

    customer_send = cloud.customers.sent[-1]
    assert fired.status == 200 and fired.source_ip == BR_CUSTOMERS[0]
    assert customer_send.argv[:3] == ["sudo", "setpriv", "--reuid=cr-users"]
    assert f"--interface {BR_CUSTOMERS[0]}" in customer_send.text
    assert f"X-Request-ID: {fired.marker}" in customer_send.text
    assert not cloud.box.matching(fired.marker)


def test_a_customer_send_from_an_attack_address_is_refused(spent_round):
    with pytest.raises(errors.Invalid):
        service.send_as_customer(spent_round, RU, "GET", "/")
    with pytest.raises(errors.Invalid):
        service.fire_benign(spent_round, "board-normal-search-with-apostrophe", US)


def test_the_customer_origins_never_offer_an_attack_address(attack_round):
    offered = {address for origin in origins.customer_origins(attack_round) for address in origin["addresses"]}

    assert offered == set(CUSTOMERS)
