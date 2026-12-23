import ipaddress
import random

import pytest

from domain.addresses import attacker_held, customers_held, people_of, split

SUBNETS = {"ru": "5.188.10.0/24", "by": "5.188.10.0/24", "google": "66.249.64.0/27", "kakao": "211.249.246.98/31",
           "uptimerobot": "3.12.251.153/32"}
FIXED = "5.188.10.10"


@pytest.mark.parametrize("seed", range(20))
def test_customers_and_the_attacker_draw_their_own_addresses_of_their_block_and_never_a_fixed_one(seed):
    asked = {"by": 100, "ru": 152, "google": 2, "kakao": 2, "uptimerobot": 1}
    held = split(asked, ["ru"], SUBNETS, [FIXED, ""], random.Random(seed))
    customers = [address for placed in held["customers"].values() for address in placed]
    everyone = [*held["attacker"].values(), *customers]

    assert set(held["attacker"]) == {"ru"}
    assert {origin: len(placed) for origin, placed in held["customers"].items()} == asked
    assert len(set(everyone)) == len(everyone) and FIXED not in everyone
    assert all(ipaddress.ip_address(address) in list(ipaddress.ip_network(SUBNETS[origin]).hosts())
               for origin, placed in held["customers"].items() for address in placed)


def test_an_attacker_and_customers_of_one_block_get_another_draw_in_another_round():
    drawn = [split({"ru": 1, "us": 0}, ["us", "ru"], {**SUBNETS, "us": "73.0.0.0/24"}, [FIXED], random.Random(seed)) for seed in range(9)]

    assert len({(one["attacker"]["ru"], *one["customers"]["ru"]) for one in drawn}) == 9
    assert all(one["customers"]["us"] == [] and one["attacker"]["us"].startswith("73.0.0.") for one in drawn)


def test_an_attacker_whose_block_is_all_reserved_keeps_the_address_its_box_booted_with():
    held = split({"uptimerobot": 0}, ["uptimerobot"], SUBNETS, ["3.12.251.153"], random.Random(1))

    assert (held["attacker"], attacker_held("uptimerobot", "3.12.251.153", held)) == ({}, "3.12.251.153")


def test_each_side_sends_from_the_drawn_addresses_once_a_round_holds_them():
    booted = [{"id": "us", "addresses": ["73.0.0.11"]}, {"id": "google", "addresses": ["66.249.64.10"]}]

    assert customers_held(booted, None) == booted
    assert customers_held(booted, {"customers": {"us": ["73.0.0.200", "73.0.0.7"], "google": []}}) == [
        {"id": "us", "addresses": ["73.0.0.7", "73.0.0.200"]}]
    assert [attacker_held("ru", FIXED, held) for held in (None, {}, {"attacker": {"us": "73.0.0.9"}},
                                                             {"attacker": {"ru": "5.188.10.77"}})] == [FIXED, FIXED, FIXED, "5.188.10.77"]


def test_the_addresses_people_send_from_leave_out_a_crawler_s_and_its_operator_s():
    origins = [{"id": "br", "addresses": ["177.54.144.11"]}, {"id": "google", "addresses": ["66.249.64.10"], "operator": "Google"},
               {"id": "us", "addresses": ["73.0.0.11", "73.0.0.12"], "operator": ""}]

    assert people_of(origins, ["73.0.0.12"]) == ["177.54.144.11", "73.0.0.11"]
