import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def pick_origins():
    loader = SourceFileLoader("pick_origins", str(ROOT / "bin/pick-origins"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("pick_origins", loader))
    loader.exec_module(module)
    return module


@pytest.mark.parametrize(("shares", "total", "needed"), [
    ([10, 0.1, 0.1, 0.1], 3, 5),
    ([1] * 6 + [0.01] * 4, 7, 10),
])
def test_shares_whose_one_address_each_already_exceeds_the_total_are_refused_naming_what_they_come_to(
        shares, total, needed):
    with pytest.raises(SystemExit, match=f"come to {needed} addresses, more than the {total} to share"):
        given = pick_origins().allocate(shares, total)
        pytest.fail(f"{len(shares)} countries got {given}, {sum(given)} addresses out of {total}")


def test_the_committed_shares_hand_out_every_address_and_at_least_one_to_each_country():
    module = pick_origins()

    given = module.allocate([share for _, _, share in module.SHARES], module.ADDRESSES)

    assert sum(given) == module.ADDRESSES and min(given) >= 1
    assert given == sorted(given, reverse=True)


def test_the_addresses_left_after_the_whole_parts_go_to_the_largest_remainders():
    assert pick_origins().allocate([3.6, 2.6, 1.8], 10) == [5, 3, 2]
