import json

import pytest

from cr.config import EdgeConfig
from sandbox import edge
from sandbox.runner import RangeUnavailable
from testing.fakes import FakeRunner


def test_spending_an_origin_adds_it_to_the_spent_set_and_drops_its_open_connections():
    router = FakeRunner()

    edge.spend(router, "5.188.10.10")

    assert router.sent[0].argv == ["nft", "add element ip edge spent { 5.188.10.10 }"]
    assert router.sent[1].argv == ["conntrack", "-D", "-s", "5.188.10.10"]


def test_an_origin_with_no_open_connection_is_still_spent():
    router = FakeRunner().answer("conntrack", "0 flow entries have been deleted", 1)

    edge.spend(router, "5.188.10.10")

    assert router.sent[0].argv == ["nft", "add element ip edge spent { 5.188.10.10 }"]
    assert router.sent[1].argv == ["conntrack", "-D", "-s", "5.188.10.10"]


def test_a_conntrack_that_fails_otherwise_is_reported():
    with pytest.raises(RangeUnavailable):
        edge.spend(FakeRunner().answer("conntrack", "conntrack: command not found", 127), "5.188.10.10")


def test_refilling_adds_the_pool_and_the_spent_addresses_in_one_load():
    router = FakeRunner()

    edge.refill(router, ["5.188.10.10", "103.152.220.11", "5.188.10.10"], ["103.152.220.12"])

    [load] = router.sent
    assert load.argv == ["nft", "-f", "-"]
    assert load.stdin == ("add element ip edge pool { 5.188.10.10, 103.152.220.11 }\n"
                          "add element ip edge spent { 103.152.220.12 }\n")


def test_restarting_empties_both_sets_and_adds_the_new_addresses_in_one_load():
    router = FakeRunner()

    edge.restart(router, ["5.188.10.10"], [])

    [load] = router.sent
    assert load.argv == ["nft", "-f", "-"]
    assert load.stdin == ("flush set ip edge pool\n"
                          "flush set ip edge spent\n"
                          "add element ip edge pool { 5.188.10.10 }\n")


def test_nothing_to_add_sends_nothing():
    router = FakeRunner()

    edge.refill(router, [], [])
    edge.admit(router, [])

    assert router.sent == []


@pytest.mark.parametrize("address", ["5.188.10.10 }; flush ruleset; {", "5.188.10.0/24", "::1", ""])
def test_only_single_ipv4_addresses_reach_the_router(address):
    with pytest.raises(ValueError):
        edge.spend(FakeRunner(), address)


def test_the_set_names_come_from_config():
    router = FakeRunner()

    edge.admit(router, ["5.188.10.10"], EdgeConfig(family="inet", table="range", pool="allowed"))

    assert router.sent[0].stdin == "add element inet range allowed { 5.188.10.10 }\n"


def test_a_set_is_listed_from_nft_s_json():
    listing = {"nftables": [{"metainfo": {}}, {"set": {"name": "spent", "elem": ["5.188.10.10", "1.128.0.10"]}}]}

    assert edge.listed(FakeRunner().answer("list set", json.dumps(listing)), "spent") == {"5.188.10.10", "1.128.0.10"}


def test_a_router_that_refuses_is_range_unavailable():
    with pytest.raises(RangeUnavailable):
        edge.spend(FakeRunner().answer("add element", "Error: No such file or directory; set spent", 1), "5.188.10.10")



def site_certificate(folder, name="w1.range.fsl.aps.or.kr"):
    import subprocess

    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={name}",
                    "-keyout", str(folder / edge.KEY), "-out", str(folder / edge.CHAIN)],
                   capture_output=True, check=True, timeout=60)
    return folder


def test_the_held_certificate_is_read_from_the_platform_s_folder_with_the_fingerprint_openssl_prints(tmp_path):
    import subprocess

    folder = site_certificate(tmp_path / "range-tls")
    printed = subprocess.run(["openssl", "x509", "-in", str(folder / edge.CHAIN), "-noout", "-fingerprint", "-sha256"],
                             capture_output=True, text=True, check=True).stdout.strip().split("=", 1)[1]

    held = edge.held_certificate(str(folder))

    assert held.fingerprint == printed and held.key == (folder / edge.KEY).read_text()
    assert edge.held_certificate(str(tmp_path / "none")) is None


def test_the_edge_is_handed_the_chain_and_key_on_stdin_only_when_it_serves_another_certificate(tmp_path):
    held = edge.held_certificate(str(site_certificate(tmp_path / "range-tls")))
    serving = FakeRunner().answer("--fingerprint", "AA:BB\n").answer(f"{edge.CERTIFICATE_TOOL}", "")
    serving.answers.insert(0, (edge.CERTIFICATE_TOOL, f"{held.fingerprint}\n", 0))
    serving.answers.insert(0, (f"{edge.CERTIFICATE_TOOL} --fingerprint", "AA:BB\n", 0))

    assert edge.certified(serving, held) is True
    [read, handed] = serving.sent
    assert read.argv == [edge.CERTIFICATE_TOOL, "--fingerprint"]
    assert handed.argv == [edge.CERTIFICATE_TOOL], "the key travels on stdin, never in a command line ps shows"
    assert handed.stdin == held.chain.rstrip("\n") + "\n" + held.key.rstrip("\n") + "\n"

    current = FakeRunner().answer("--fingerprint", f"{held.fingerprint}\n")
    assert edge.certified(current, held) is False and len(current.sent) == 1


def test_an_edge_that_does_not_end_up_serving_the_handed_certificate_is_an_error(tmp_path):
    held = edge.held_certificate(str(site_certificate(tmp_path / "range-tls")))

    with pytest.raises(RangeUnavailable, match="after taking"):
        edge.hand_certificate(FakeRunner().answer(edge.CERTIFICATE_TOOL, "CC:DD\n"), held)
    with pytest.raises(RangeUnavailable, match="take the site certificate"):
        edge.hand_certificate(FakeRunner().answer(edge.CERTIFICATE_TOOL, "the key does not belong", 1), held)
