import pytest

from cr.config import BoxConfig
from sandbox import customers
from sandbox.runner import Node, Segment, Shape
from testing.fakes import FakeRunner, ip_stubbed
from tests.shimmed import Host

ADDRESSES = ["103.152.220.77", "66.249.64.3"]


def test_customers_stand_on_their_own_box_s_addresses_of_each_origin_and_never_on_kali_s():
    kali, box = "cr-kali", "cr-infra"
    segments = [Segment(id=origin, name="Internet", origin=label, subnet=f"{net}.0/24", nodes=(
        Node(kali, f"{net}.10"), *(Node(box, f"{net}.{host}") for host in hosts))) for origin, label, net, hosts in (
            ("ru", "Russia", "5.188.10", ()), ("kr", "Korea", "121.134.88", (7,)),
            ("hk", "Hong Kong", "103.152.220", (100, 11)), ("mgmt", "", "172.29.0", (12,)))]

    found = customers.customer_origins(Shape(segments=tuple(segments), sensors=()), BoxConfig(attacker=kali, customers=box))

    assert [(origin["id"], origin["label"], origin["addresses"]) for origin in found] == [
        ("hk", "Hong Kong", ["103.152.220.11", "103.152.220.100"]), ("kr", "Korea", ["121.134.88.7"])]
    assert customers.as_customer(["curl"]) == [
        "sudo", "setpriv", "--reuid=cr-users", "--regid=cr-users", "--init-groups", "curl"]


def test_holding_the_round_s_addresses_empties_the_customers_link_first():
    box = FakeRunner()

    customers.hold(box, ADDRESSES)

    script = box.sent[0].argv[3]
    assert script.index("ip addr flush dev customers") < script.index("103.152.220.77/32") < script.index(
        "66.249.64.3/32")


@pytest.mark.parametrize("failing", [
    ["addr replace 66.249.64.3/32 dev customers"],
    ["link show customers", "link add customers type dummy"],
    ["link set customers up"],
])
def test_holding_fails_when_the_link_or_any_address_could_not_be_set(tmp_path, failing):
    with pytest.raises(customers.CustomersUnavailable, match="Cannot assign requested address"):
        customers.hold(ip_stubbed(tmp_path, failing=failing), ADDRESSES)


@pytest.mark.parametrize("said, started, action", [
    ("cr.customers=started\n", True, f"systemctl start {customers.SERVICE}"),
    ("cr.customers=changed\n", False, f"systemctl kill -s HUP {customers.SERVICE}"),
])
def test_a_plan_is_in_place_before_the_customers_program_is_started_or_told_to_reread_it(said, started, action):
    box = FakeRunner().answer("systemctl", said)

    assert customers.run(box, '{"rate": 1}') is started
    [sent] = box.sent
    assert sent.stdin == '{"rate": 1}'
    assert sent.argv[3].index(f"mv {customers.PLAN}.new {customers.PLAN}") < sent.argv[3].index(action)


def test_stopping_takes_the_plan_away_so_a_box_that_restarts_sends_no_customer(tmp_path):
    host = Host(tmp_path, systemctl='echo "$*" >> "$ROOT/log"')
    plan = host.write(customers.PLAN, "{}")
    box = FakeRunner()

    customers.stop(box)

    assert host.run(box.sent[0].argv[3]).returncode == 0
    assert host.log() == [f"stop {customers.SERVICE}"] and not plan.exists()


def test_records_are_read_between_the_markers_and_a_cut_reply_is_refused():
    box = FakeRunner().answer("tail -c +11", 'cr.records=\n{"marker": "m1"}\n\n=cr.records\n')

    assert customers.records(box, 10, 100) == '{"marker": "m1"}\n'
    with pytest.raises(customers.CustomersUnavailable):
        customers.records(FakeRunner().answer("tail", 'cr.records=\n{"mar'), 0, 100)
