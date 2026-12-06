from __future__ import annotations

import ipaddress
import random

from domain.addresses import ATTACKER, CUSTOMERS, Block, customers_held, drawn, split

COUNTRY = "5.188.10.0/24"
CRAWLER = "66.249.64.0/27"
PAIR = "211.249.246.98/31"
SINGLE = "3.12.251.153/32"
FIXED = "5.188.10.10"


def blocks() -> list[Block]:
    return [Block("ru", COUNTRY, 40), Block("google", CRAWLER, 2), Block("kakao", PAIR, 2),
            Block("uptimerobot", SINGLE, 1)]


def test_every_drawn_address_is_a_host_of_its_own_block():
    found = drawn(blocks(), [FIXED], random.Random(1))
    for block in blocks():
        network = ipaddress.ip_network(block.cidr)
        assert len(found[block.key]) == block.count
        assert all(ipaddress.ip_address(one) in network for one in found[block.key])
        assert all(one not in (str(network.network_address), str(network.broadcast_address))
                   for one in found[block.key]) or network.prefixlen >= 31


def test_a_slash_27_is_drawn_among_its_thirty_hosts_not_a_slash_24s():
    seen = set()
    for seed in range(200):
        seen.update(drawn([Block("google", CRAWLER, 2)], [], random.Random(seed))["google"])
    assert seen <= {f"66.249.64.{host}" for host in range(1, 31)}
    assert len(seen) > 20


def test_no_address_repeats_within_a_round():
    found = drawn([Block("a", COUNTRY, 100), Block("b", COUNTRY, 100)], [FIXED], random.Random(7))
    every = [one for held in found.values() for one in held]
    assert len(every) == len(set(every)) == 200


def test_reserved_addresses_are_never_drawn():
    for seed in range(50):
        found = drawn([Block("ru", COUNTRY, 253)], [FIXED, "5.188.10.1"], random.Random(seed))
        assert FIXED not in found["ru"] and "5.188.10.1" not in found["ru"]


def test_blocks_full_to_their_count_keep_their_addresses():
    for seed in range(20):
        found = drawn(blocks(), [FIXED], random.Random(seed))
        assert found["kakao"] == ("211.249.246.98", "211.249.246.99")
        assert found["uptimerobot"] == ("3.12.251.153",)


def test_the_draw_differs_across_seeds():
    assert len({drawn(blocks(), [FIXED], random.Random(seed))["ru"] for seed in range(10)}) == 10


def test_customers_and_the_attacker_never_share_an_address():
    for seed in range(100):
        held = split({"ru": 0, "us": 34, "google": 2}, ["ru", "us"],
                     {"ru": COUNTRY, "us": "73.0.0.0/24", "google": CRAWLER}, [FIXED], random.Random(seed))
        attackers = set(held[ATTACKER].values())
        served = {one for placed in held[CUSTOMERS].values() for one in placed}
        assert set(held[ATTACKER]) == {"ru", "us"}
        assert len(held[CUSTOMERS]["us"]) == 34 and len(held[CUSTOMERS]["google"]) == 2
        assert held[CUSTOMERS]["ru"] == []
        assert not attackers & served
        assert FIXED not in attackers


def test_customers_read_the_draw_once_it_is_held():
    booted = [{"id": "us", "addresses": ["73.0.0.11"]}, {"id": "google", "addresses": ["66.249.64.10"]}]
    assert customers_held(booted, None) == booted
    held = {CUSTOMERS: {"us": ["73.0.0.200", "73.0.0.7"], "google": ["66.249.64.3"]}}
    assert customers_held(booted, held) == [{"id": "us", "addresses": ["73.0.0.7", "73.0.0.200"]},
                                            {"id": "google", "addresses": ["66.249.64.3"]}]
