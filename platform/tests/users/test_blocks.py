import pytest
from rest_framework.test import APIClient

from tests.conftest import PASSWORD
from tests.shape import refused
from users import blocks

WRONG = "wrong-password-0"


def attempt(browser, username, password=WRONG, address=None):
    extra = {"REMOTE_ADDR": address} if address else {}
    return browser.post("/api/auth/login/", {"username": username, "password": password}, format="json", **extra)


def fail(browser, username, times, address=None):
    return [attempt(browser, username, address=address) for _ in range(times)][-1]


def test_a_learner_address_is_blocked_after_ten_failures_even_for_the_right_password(browser, learner):
    last = fail(browser, "learner", blocks.TIERS["learner"]["failures"])

    found = refused(last, 429, "sign_in_blocked")
    assert found["params"]["by"] == "address" and found["params"]["until"]
    assert 0 < int(last["Retry-After"]) <= blocks.TIERS["learner"]["blocked_for"]
    refused(attempt(browser, "learner", PASSWORD), 429, "sign_in_blocked")


def test_a_staff_username_is_blocked_after_its_tier_s_failures(browser, staff):
    assert fail(browser, "operator", blocks.TIERS["staff"]["failures"] - 1).status_code == 401

    refused(attempt(browser, "operator"), 429, "sign_in_blocked")


def test_the_platform_host_is_never_blocked(browser, learner):
    fail(browser, "learner", 12, address="127.0.0.1")

    assert attempt(browser, "learner", PASSWORD, address="127.0.0.1").status_code == 200


def test_a_success_clears_the_address_count(browser, learner):
    fail(browser, "learner", blocks.TIERS["learner"]["failures"] - 1)
    assert attempt(browser, "learner", PASSWORD).status_code == 200

    assert attempt(browser, "learner").status_code == 401


def test_a_success_leaves_the_failures_against_another_account_counted(browser, staff, learner, make_user):
    make_user("other")
    fail(browser, "operator", blocks.TIERS["staff"]["failures"] - 1)
    fail(browser, "other", blocks.TIERS["learner"]["failures"] - 1)
    assert attempt(browser, "learner", PASSWORD).status_code == 200
    assert attempt(browser, "other", PASSWORD).status_code == 200

    found = refused(attempt(browser, "operator"), 429, "sign_in_blocked")
    assert found["params"]["by"] == "address"


def test_a_learner_s_own_success_clears_only_its_own_failures(browser, learner, make_user):
    make_user("other")
    limit = blocks.TIERS["learner"]["failures"]
    fail(browser, "learner", limit // 2)
    fail(browser, "other", limit - limit // 2 - 1)
    assert attempt(browser, "learner", PASSWORD).status_code == 200

    assert fail(browser, "other", limit // 2).status_code == 401
    refused(attempt(browser, "other"), 429, "sign_in_blocked")


def test_a_password_change_clears_only_the_failures_of_the_account_that_changed_it(browser, staff, learner):
    fail(browser, "operator", blocks.TIERS["staff"]["failures"] - 1)
    assert attempt(browser, "learner", PASSWORD).status_code == 200
    changed = browser.post("/api/auth/password/", {"current_password": PASSWORD, "new_password": "violet-harbour-1187"},
                           format="json")
    assert changed.status_code == 200

    refused(attempt(browser, "operator"), 429, "sign_in_blocked")


IPV6_HOME = "2001:db8:1:2"


def test_ipv6_addresses_are_counted_and_blocked_per_slash_64(browser, staff, learner):
    limit = blocks.TIERS["learner"]["failures"]
    for number in range(limit):
        attempt(browser, "learner", address=f"{IPV6_HOME}:{number:x}:{number + 7:x}::{number + 1:x}")

    found = refused(attempt(browser, "learner", PASSWORD, address=f"{IPV6_HOME}::abcd"), 429, "sign_in_blocked")
    assert found["params"]["by"] == "address"
    assert attempt(browser, "learner", PASSWORD, address="2001:db8:1:3::1").status_code == 200
    desk = APIClient()
    desk.force_authenticate(staff)
    assert [block["value"] for block in desk.get("/api/staff/blocks/").json()] == [f"{IPV6_HOME}::/64"]


@pytest.mark.parametrize(("given", "counted"), [
    ("198.51.100.7", "198.51.100.7"), ("::ffff:198.51.100.7", "198.51.100.7"),
    ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"), ("2001:db8::5", "2001:db8::/64"),
    ("2001:DB8:0:0:1::", "2001:db8::/64"), ("", ""),
])
def test_an_address_is_counted_whole_for_ipv4_and_by_its_slash_64_for_ipv6(given, counted):
    assert blocks.counted_network(given) == counted


def test_one_browser_failing_from_two_addresses_blocks_only_the_addresses_it_failed_from(browser, learner):
    limit = blocks.TIERS["learner"]["failures"]
    fail(browser, "learner", limit // 2, address="198.51.100.1")
    fail(browser, "learner", limit - limit // 2, address="198.51.100.2")

    for failed_from in ("198.51.100.1", "198.51.100.2"):
        found = refused(attempt(browser, "learner", PASSWORD, address=failed_from), 429, "sign_in_blocked")
        assert found["params"]["by"] == "fingerprint"
    assert attempt(browser, "learner", PASSWORD, address="198.51.100.3").status_code == 200


def test_the_same_browser_from_a_new_address_is_blocked_after_its_first_failure(browser, learner):
    limit = blocks.TIERS["learner"]["failures"]
    fail(browser, "learner", limit // 2, address="198.51.100.1")
    fail(browser, "learner", limit - limit // 2, address="198.51.100.2")

    found = refused(attempt(browser, "learner", address="198.51.100.4"), 429, "sign_in_blocked")
    assert found["params"]["by"] == "fingerprint"


def test_a_fingerprint_block_never_refuses_an_address_that_did_not_fail(browser, staff, learner):
    limit = blocks.TIERS["staff"]["failures"]
    fail(browser, "operator", limit - 1, address="198.51.100.1")
    fail(browser, "operator", 1, address="198.51.100.2")

    assert attempt(browser, "operator", PASSWORD, address="198.51.100.9").status_code == 200
    assert attempt(browser, "learner", PASSWORD, address="203.0.113.5").status_code == 200


def test_staff_list_the_standing_blocks_and_lift_one(browser, staff, learner):
    fail(browser, "learner", blocks.TIERS["learner"]["failures"])
    desk = APIClient()
    desk.force_authenticate(staff)

    listed = desk.get("/api/staff/blocks/").json()
    assert [(block["kind"], block["username"], block["failures"]) for block in listed] == [("address", "learner", 10)]

    assert desk.delete(f"/api/staff/blocks/{listed[0]['id']}/").status_code == 204
    assert desk.get("/api/staff/blocks/").json() == []
    assert attempt(browser, "learner").status_code == 401
    assert attempt(browser, "learner", PASSWORD).status_code == 200


def test_lifting_a_block_that_is_gone_is_not_found(as_staff):
    refused(as_staff.delete("/api/staff/blocks/999/"), 404, "unknown_block")


def test_a_learner_cannot_see_the_blocks(as_learner):
    refused(as_learner.get("/api/staff/blocks/"), 403, "not_staff")
