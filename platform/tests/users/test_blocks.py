from datetime import timedelta

import pytest
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APIClient

from tests.conftest import PASSWORD
from tests.shape import refused
from users import blocks
from users.models import SignInBlock, SignInCount

TIERS = [("learner", 10, 15 * 60, 10), ("operator", 3, 60 * 60, 5)]


@pytest.fixture(autouse=True)
def accounts(learner, staff):
    return learner, staff


@pytest.fixture
def desk(staff):
    made = APIClient()
    made.force_authenticate(staff)
    return made


def attempt(browser, username, password="wrong-password-0", address="198.51.100.7"):
    return browser.post("/api/auth/login/", {"username": username, "password": password}, format="json", REMOTE_ADDR=address)


def fail(browser, username, times, address="198.51.100.7"):
    answers = [attempt(browser, username, address=address).status_code for _ in range(times)]
    assert answers == [401] * times


@pytest.mark.parametrize("username, failures, seconds, _", TIERS)
def test_an_address_is_blocked_after_its_account_s_number_of_failures_even_for_the_right_password(browser, username, failures, seconds, _):
    fail(browser, username, failures - 1)

    last = attempt(browser, username)

    found = refused(last, 429, "sign_in_blocked")
    assert found["params"]["by"] == "address" and seconds - 5 <= int(last["Retry-After"]) <= seconds
    refused(attempt(browser, username, PASSWORD), 429, "sign_in_blocked")
    assert attempt(browser, username, PASSWORD, address="198.51.100.8").status_code == 200


def test_a_failure_after_the_block_ended_blocks_again_while_the_hour_of_its_count_runs(browser):
    fail(browser, "operator", 2)
    refused(attempt(browser, "operator"), 429, "sign_in_blocked")
    SignInBlock.objects.update(until=timezone.now() - timedelta(seconds=1))

    refused(attempt(browser, "operator"), 429, "sign_in_blocked")
    SignInBlock.objects.update(until=timezone.now() - timedelta(seconds=1))
    SignInCount.objects.update(until=timezone.now() - timedelta(seconds=1))
    fail(browser, "operator", 2)


def test_a_count_ends_an_hour_after_its_first_failure_not_its_last(browser):
    fail(browser, "learner", 1)
    started = dict(SignInCount.objects.values_list("key", "until"))

    fail(browser, "learner", 1)

    assert dict(SignInCount.objects.values_list("key", "until")) == started
    assert all(abs(until - timezone.now() - timedelta(hours=1)) < timedelta(seconds=5) for until in started.values())


def test_staff_see_each_standing_block_and_lift_the_one_they_choose(browser, desk):
    for address in ("198.51.100.7", "198.51.100.8"):
        fail(browser, "operator", 2, address=address)
        refused(attempt(browser, "operator", address=address), 429, "sign_in_blocked")

    listed = {block["value"]: block for block in desk.get("/api/staff/blocks/").json()}
    assert {value: (block["username"], block["failures"]) for value, block in listed.items()} == {
        "198.51.100.7": ("operator", 3), "198.51.100.8": ("operator", 3)}
    assert desk.delete(f"/api/staff/blocks/{listed['198.51.100.7']['id']}/").status_code == 204

    assert [block["value"] for block in desk.get("/api/staff/blocks/").json()] == ["198.51.100.8"]
    fail(browser, "operator", 1, address="198.51.100.7")
    refused(attempt(browser, "operator", PASSWORD, address="198.51.100.8"), 429, "sign_in_blocked")
    refused(desk.delete(f"/api/staff/blocks/{listed['198.51.100.7']['id']}/"), 404, "unknown_block")


def test_ipv6_failures_block_the_whole_slash_64_they_came_from(browser):
    for number in range(2):
        fail(browser, "operator", 1, address=f"2001:db8:1:2:{number:x}::{number + 7:x}")

    refused(attempt(browser, "operator", address="2001:db8:1:2:9::1"), 429, "sign_in_blocked")

    refused(attempt(browser, "learner", PASSWORD, address="2001:db8:1:2::abcd"), 429, "sign_in_blocked")
    assert attempt(browser, "learner", PASSWORD, address="2001:db8:1:3::1").status_code == 200


@pytest.mark.parametrize("given, counted", [
    ("198.51.100.7", "198.51.100.7"), ("::ffff:198.51.100.7", "198.51.100.7"), ("2001:DB8:0:0:1::", "2001:db8::/64"),
    ("fe80::1%eth0", "fe80::/64"), ("", "")])
def test_an_address_is_counted_the_same_however_it_is_written(given, counted):
    assert blocks.counted_network(given) == counted


@pytest.mark.parametrize("success", [
    lambda browser: attempt(browser, "learner", PASSWORD),
    lambda browser: browser.post("/api/auth/password/", {"current_password": PASSWORD, "new_password": "violet-harbour-1187"}, format="json",
                                 REMOTE_ADDR="198.51.100.7"),
], ids=["sign-in", "password change"])
def test_a_success_forgives_the_failures_of_its_own_account_and_no_other(browser, make_user, success):
    make_user("other")
    browser.login(username="learner", password=PASSWORD)
    fail(browser, "learner", 2)
    fail(browser, "other", 4)
    fail(browser, "operator", 2)

    assert success(browser).status_code == 200

    fail(browser, "other", 5)
    refused(attempt(browser, "operator"), 429, "sign_in_blocked")
    fail(browser, "other", 1, address="198.51.100.8")
    assert blocks.challenged("other")


@pytest.mark.parametrize("username, _, __, failures", TIERS)
def test_a_username_guessed_at_from_many_addresses_is_challenged_until_its_owner_signs_in(username, _, __, failures):
    def guessed(number):
        blocks.failed(RequestFactory().post("/", REMOTE_ADDR=f"198.51.100.{number}"), username)

    for number in range(1, failures):
        guessed(number)
    assert not blocks.challenged(username)
    guessed(failures)

    assert [name for name in ("learner", "operator") if blocks.challenged(name)] == [username]
    blocks.succeeded(RequestFactory().post("/", REMOTE_ADDR="198.51.100.99"), username)
    assert not blocks.challenged(username)


def test_the_platform_host_is_never_blocked_and_counts_for_nothing(browser):
    fail(browser, "operator", 12, address="127.0.0.1")

    assert not SignInCount.objects.exists()
    assert attempt(browser, "operator", PASSWORD, address="127.0.0.1").status_code == 200
