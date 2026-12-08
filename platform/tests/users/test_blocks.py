from datetime import timedelta

import secrets

import pytest
from django.core.cache import cache
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APIClient

from tests.conftest import CALLER, PASSWORD
from tests.shape import refused
from users import blocks
from users.models import SignInBlock, SignInCount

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


BROWSER = {"HTTP_USER_AGENT": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0", "HTTP_ACCEPT_LANGUAGE": "ko-KR"}


def test_one_browser_failing_from_many_addresses_never_blocks_the_same_browser_elsewhere(browser, staff, learner):
    browser.credentials(**BROWSER)
    limit = blocks.TIERS["staff"]["failures"]
    for number in range(4):
        fail(browser, "operator", limit - 1, address=f"198.51.100.{number + 1}")

    assert attempt(browser, "operator", PASSWORD, address="198.51.100.9").status_code == 200
    assert attempt(browser, "learner", PASSWORD, address="203.0.113.5").status_code == 200
    assert not blocks.standing_blocks().exists()


def test_a_standing_block_of_the_retired_browser_kind_refuses_no_one_and_is_not_listed(browser, staff, learner):
    SignInBlock.objects.create(kind="fingerprint", value=f"{'a' * 32} {CALLER}", username="learner",
                               reason="learner-failures", failures=10, until=timezone.now() + timedelta(minutes=15))

    assert attempt(browser, "learner", PASSWORD).status_code == 200
    desk = APIClient()
    desk.force_authenticate(staff)
    assert desk.get("/api/staff/blocks/").json() == []


def test_failures_against_one_username_from_any_address_count_toward_its_challenge(browser, staff, learner):
    for number in range(blocks.TIERS["staff"]["challenged_after"] - 1):
        attempt(browser, "operator", address=f"2001:db8:{number + 1:x}::1")
    assert not blocks.challenged("operator")

    attempt(browser, "operator", address="198.51.100.77")

    assert blocks.challenged("operator") and not blocks.challenged("learner")


def test_a_learner_username_is_challenged_after_its_own_tier_s_failures(browser, learner):
    for number in range(blocks.TIERS["learner"]["challenged_after"] - 1):
        attempt(browser, "learner", address=f"198.51.100.{number + 1}")
    assert not blocks.challenged("learner")

    attempt(browser, "learner", address="198.51.100.200")

    assert blocks.challenged("learner")


def test_a_success_clears_the_username_s_challenge_count(browser, staff):
    for number in range(blocks.TIERS["staff"]["challenged_after"]):
        attempt(browser, "operator", address=f"198.51.100.{number + 1}")
    assert attempt(browser, "operator", PASSWORD, address="198.51.100.99").status_code == 200

    assert not blocks.challenged("operator")


def test_the_platform_host_never_counts_toward_a_challenge(browser, staff):
    fail(browser, "operator", 12, address="127.0.0.1")

    assert not blocks.challenged("operator")


def failed_from(address, username):
    blocks.failed(RequestFactory().post("/api/auth/login/", REMOTE_ADDR=address), username)


def test_junk_failures_for_random_usernames_never_evict_a_staff_username_s_challenge_count(staff):
    for number in range(blocks.TIERS["staff"]["challenged_after"] - 1):
        failed_from(f"198.51.100.{number + 1}", "operator")
    for number in range(500):
        failed_from(f"203.0.{number // 250}.{number % 250 + 1}", f"junk-{secrets.token_hex(8)}")
    assert not blocks.challenged("operator")

    failed_from("192.0.2.7", "operator")

    assert blocks.challenged("operator")


def test_the_counts_are_stored_rows_that_outlive_the_process_cache(staff):
    for number in range(blocks.TIERS["staff"]["challenged_after"]):
        failed_from(f"198.51.100.{number + 1}", "operator")

    cache.clear()

    assert blocks.challenged("operator")
    assert SignInCount.objects.get(key=blocks.username_failures("operator")).count == blocks.TIERS["staff"]["challenged_after"]


def test_a_count_past_its_hour_is_gone_and_its_row_is_deleted_by_the_next_failure(staff):
    for number in range(blocks.TIERS["staff"]["challenged_after"]):
        failed_from(f"198.51.100.{number + 1}", "operator")
    SignInCount.objects.update(until=timezone.now() - timedelta(seconds=1))
    assert not blocks.challenged("operator")

    failed_from("192.0.2.7", "someone")

    assert sorted(SignInCount.objects.values_list("key", flat=True)) == sorted([
        blocks.address_failures("learner", "192.0.2.7"), blocks.account_failures("learner", "192.0.2.7", "someone"),
        blocks.username_failures("someone")])
    failed_from("192.0.2.8", "operator")
    assert SignInCount.objects.get(key=blocks.username_failures("operator")).count == 1


def test_a_count_keeps_the_hour_its_first_failure_started(staff):
    failed_from("192.0.2.7", "operator")
    started = SignInCount.objects.get(key=blocks.username_failures("operator")).until

    failed_from("192.0.2.8", "operator")

    assert SignInCount.objects.get(key=blocks.username_failures("operator")).until == started


def test_a_failure_after_a_learner_block_ends_blocks_again_while_the_count_s_hour_runs(browser, learner):
    fail(browser, "learner", blocks.TIERS["learner"]["failures"])
    SignInBlock.objects.update(until=timezone.now() - timedelta(seconds=1))
    assert blocks.standing(RequestFactory().post("/api/auth/login/", REMOTE_ADDR=CALLER)) is None

    refused(attempt(browser, "learner"), 429, "sign_in_blocked")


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
