import json
import subprocess

import pytest

from sandbox import edge
from sandbox.runner import RangeUnavailable
from testing.fakes import FakeEdge, FakeRunner

SPENT = ["nft", "add element ip edge spent { 5.188.10.10 }"]


@pytest.mark.parametrize("said, exit_code", [("1 flow entries have been deleted", 0), ("0 flow entries", 1)])
def test_a_spent_origin_joins_the_spent_set_and_then_loses_its_open_connections_if_it_has_any(said, exit_code):
    router = FakeRunner().answer("conntrack", said, exit_code)

    edge.spend(router, "5.188.10.10")

    assert [sent.argv for sent in router.sent] == [SPENT, ["conntrack", "-D", "-s", "5.188.10.10"]]


@pytest.mark.parametrize("command, said, exit_code", [
    ("add element", "Error: No such file or directory; set spent", 1), ("conntrack", "command not found", 127)])
def test_an_origin_the_router_could_not_spend_is_an_error(command, said, exit_code):
    with pytest.raises(RangeUnavailable):
        edge.spend(FakeRunner().answer(command, said, exit_code), "5.188.10.10")


@pytest.mark.parametrize("address", ["5.188.10.10 }; flush ruleset; {", "5.188.10.0/24", "::1", ""])
def test_only_a_single_ipv4_address_reaches_the_router(address):
    router = FakeRunner()

    for change in (lambda: edge.spend(router, address), lambda: edge.refill(router, [address], [])):
        with pytest.raises(ValueError):
            change()
    assert router.sent == []


@pytest.mark.parametrize("change, loads", [
    (lambda router: edge.refill(router, ["5.188.10.10", "103.152.220.11", "5.188.10.10"], ["103.152.220.12"]),
     ["add element ip edge pool { 5.188.10.10, 103.152.220.11 }\nadd element ip edge spent { 103.152.220.12 }\n"]),
    (lambda router: edge.restart(router, ["5.188.10.10"], []),
     ["flush set ip edge pool\nflush set ip edge spent\nadd element ip edge pool { 5.188.10.10 }\n"]),
    (lambda router: edge.admit(router, ["5.188.10.10"]), ["add element ip edge pool { 5.188.10.10 }\n"]),
    (lambda router: edge.refill(router, [], []), []),
], ids=["refill", "restart", "admit", "nothing"])
def test_the_round_s_addresses_reach_both_sets_in_one_load(change, loads):
    router = FakeRunner()

    change(router)

    assert [(sent.argv, sent.stdin) for sent in router.sent] == [(["nft", "-f", "-"], load) for load in loads]


def test_a_set_is_listed_from_nft_s_json_with_and_without_per_element_data():
    listing = {"nftables": [{"metainfo": {}}, {"set": {"elem": ["5.188.10.10", {"elem": {"val": "1.128.0.10"}}]}}]}

    assert edge.listed(FakeRunner().answer("list set", json.dumps(listing)), "spent") == {"5.188.10.10", "1.128.0.10"}


@pytest.fixture
def held(tmp_path):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                    "-days", "2", "-subj", "/CN=w1.range.fsl.aps.or.kr", "-keyout", str(tmp_path / edge.KEY),
                    "-out", str(tmp_path / edge.CHAIN)], capture_output=True, check=True, timeout=60)
    printed = subprocess.run(["openssl", "x509", "-in", str(tmp_path / edge.CHAIN), "-noout", "-fingerprint", "-sha256"],
                             capture_output=True, text=True, check=True).stdout.strip()
    found = edge.held_certificate(str(tmp_path))
    assert printed.endswith(f"={found.fingerprint}")
    return found


def test_the_edge_is_handed_the_certificate_on_stdin_only_while_it_serves_another(held):
    router = FakeEdge()

    assert [edge.certified(router, held), edge.certified(router, held)] == [True, False]
    assert [(sent.argv, sent.stdin) for sent in router.sent if sent.stdin] == [
        ([edge.CERTIFICATE_TOOL], f"{held.chain.strip()}\n{held.key.strip()}\n")], (
        "the key never travels in a command line ps shows")


@pytest.mark.parametrize("answer, exit_code", [("CC:DD\n", 0), ("the key does not belong", 1)])
def test_an_edge_that_does_not_end_up_serving_the_handed_certificate_is_an_error(held, answer, exit_code):
    with pytest.raises(RangeUnavailable):
        edge.hand_certificate(FakeRunner().answer(edge.CERTIFICATE_TOOL, answer, exit_code), held)
