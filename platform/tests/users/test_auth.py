import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import PBKDF2PasswordHasher
from rest_framework.test import APIClient

from tests.conftest import CALLER, PASSWORD
from tests.shape import refused
from users import accounts as signin
from users import permissions as users

STRONG = "violet-harbour-1187"


def sign_in(browser, username, password=PASSWORD):
    return browser.post("/api/auth/login/", {"username": username, "password": password}, format="json")


def sign_up(browser, username, password=STRONG, email=None):
    return browser.post("/api/auth/signup/", {"email": email or f"{username}@example.com", "username": username,
                                              "password": password}, format="json")


def test_the_csrf_route_sets_the_cookie_the_console_reads(browser):
    answer = browser.get("/api/auth/csrf/")

    assert answer.status_code == 200 and answer.json() == {"ok": True}
    assert answer.cookies["cr_csrf"].value and not answer.cookies["cr_csrf"]["httponly"]


def test_signing_in_answers_what_me_reports_so_the_console_needs_no_second_read(browser, learner):
    answer = sign_in(browser, "learner")

    assert answer.status_code == 200
    assert answer.json() == {"user": "learner", "is_staff": False, "approved": True, "must_change_password": False}
    assert browser.get("/api/me/").json() == answer.json()


def test_me_tells_staff_apart(browser, staff):
    sign_in(browser, "operator")

    assert browser.get("/api/me/").json()["is_staff"] is True


@pytest.mark.parametrize("username, password", [("learner", "wrong-password-0"), ("nobody", PASSWORD)])
def test_a_wrong_password_and_an_unknown_user_get_the_same_refusal(browser, learner, username, password):
    refused(sign_in(browser, username, password), 401, "wrong_credentials")


def test_an_account_waiting_for_approval_is_told_so_only_with_its_own_password(browser, make_user):
    make_user("waiting", active=False)

    refused(sign_in(browser, "waiting"), 403, "account_pending")
    refused(sign_in(browser, "waiting", "wrong-password-0"), 401, "wrong_credentials")


def test_a_sign_up_waits_for_a_staff_approval_before_it_can_sign_in(browser, inside, staff):
    answer = sign_up(inside, "newcomer")

    assert answer.status_code == 201 and answer.json() == {"user": "newcomer", "approved": False}
    refused(sign_in(browser, "newcomer", STRONG), 403, "account_pending")

    newcomer = get_user_model().objects.get(username="newcomer")
    staff_client = APIClient()
    staff_client.force_authenticate(staff)
    assert staff_client.post(f"/api/staff/users/{newcomer.username}/approve/").json()["approved"] is True

    assert sign_in(browser, "newcomer", STRONG).status_code == 200


def test_a_taken_username_is_refused_whatever_its_case(inside, learner):
    refused(sign_up(inside, "LEARNER"), 400, "username_taken", path="username")


def test_a_weak_password_names_each_rule_it_breaks(inside):
    found = refused(sign_up(inside, "newcomer", "1234"), 400, "password_too_short", path="password")
    refused(sign_up(inside, "newcomer", "1234"), 400, "password_entirely_numeric", path="password")

    assert found["params"] == {"min_length": 8}


def test_a_username_with_other_characters_is_invalid(inside):
    refused(sign_up(inside, "two words"), 400, "invalid", path="username")


def test_missing_fields_are_required_by_path(inside):
    answer = inside.post("/api/auth/signup/", {}, format="json")

    refused(answer, 400, "required", path="username")
    refused(answer, 400, "required", path="password")
    refused(answer, 400, "required", path="email")


def test_a_sign_up_keeps_its_email_and_refuses_an_invalid_one(inside):
    assert sign_up(inside, "first", email="first@example.com").status_code == 201
    assert get_user_model().objects.get(username="first").email == "first@example.com"

    refused(sign_up(inside, "third", email="not-an-address"), 400, "invalid", path="email")


def test_a_taken_email_is_answered_as_an_accepted_sign_up_and_creates_nothing(inside):
    accepted = sign_up(inside, "first", email="first@example.com")
    taken = sign_up(inside, "second", email="FIRST@example.com")

    assert (taken.status_code, taken.json()) == (accepted.status_code, {**accepted.json(), "user": "second"})
    assert not get_user_model().objects.filter(username="second").exists()
    assert get_user_model().objects.filter(email__iexact="first@example.com").count() == 1


def test_a_taken_email_with_a_weak_password_gets_the_refusal_a_new_email_gets(inside):
    sign_up(inside, "first", email="first@example.com")

    taken = sign_up(inside, "second", "1234", email="first@example.com")
    fresh = sign_up(inside, "third", "1234", email="third@example.com")

    assert (taken.status_code, taken.json()) == (fresh.status_code, fresh.json())


def test_a_refused_sign_up_does_not_count_against_the_address(inside, learner):
    for number in range(signin.SIGN_UPS_PER_ADDRESS_PER_HOUR + 2):
        refused(sign_up(inside, f"typo{number}", "1234"), 400, "password_too_short", path="password")
    refused(sign_up(inside, "LEARNER"), 400, "username_taken", path="username")

    for number in range(signin.SIGN_UPS_PER_ADDRESS_PER_HOUR):
        assert sign_up(inside, f"newcomer{number}").status_code == 201


def test_a_taken_email_answered_as_a_sign_up_counts_against_the_address(inside):
    sign_up(inside, "first", email="first@example.com")
    for number in range(signin.SIGN_UPS_PER_ADDRESS_PER_HOUR - 1):
        assert sign_up(inside, f"again{number}", email="first@example.com").status_code == 201

    refused(sign_up(inside, "sixth"), 429, "sign_ups_throttled")
    assert not get_user_model().objects.filter(username="sixth").exists()


def test_ipv6_sign_ups_are_counted_per_slash_64(db, forget_counts, monkeypatch):
    monkeypatch.setenv("CR_SIGNUP_FROM", "2001:db8::/32")
    for number in range(signin.SIGN_UPS_PER_ADDRESS_PER_HOUR):
        caller = APIClient(REMOTE_ADDR=f"2001:db8:1:2::{number + 1:x}")
        assert sign_up(caller, f"newcomer{number}").status_code == 201

    refused(sign_up(APIClient(REMOTE_ADDR="2001:db8:1:2:ffff::9"), "one-too-many"), 429, "sign_ups_throttled")
    assert sign_up(APIClient(REMOTE_ADDR="2001:db8:1:3::1"), "next-door").status_code == 201


def test_a_sign_up_from_outside_the_internal_networks_is_refused(browser):
    refused(sign_up(browser, "outsider"), 403, "sign_up_internal_only")

    assert not get_user_model().objects.filter(username="outsider").exists()


def test_the_internal_networks_come_from_the_environment(inside, monkeypatch):
    monkeypatch.setenv("CR_SIGNUP_FROM", "192.168.2.0/24")

    refused(sign_up(inside, "newcomer"), 403, "sign_up_internal_only")


def test_one_address_signs_up_at_most_five_times_an_hour(inside):
    for number in range(signin.SIGN_UPS_PER_ADDRESS_PER_HOUR):
        assert sign_up(inside, f"newcomer{number}").status_code == 201

    answer = sign_up(inside, "one-too-many")

    refused(answer, 429, "sign_ups_throttled")
    assert answer["Retry-After"] == "3600"
    assert not get_user_model().objects.filter(username="one-too-many").exists()


def test_sign_up_closes_while_too_many_accounts_wait(inside, make_user, monkeypatch):
    monkeypatch.setattr(signin, "PENDING_AT_MOST", 2)
    make_user("waiting1", active=False)
    make_user("waiting2", active=False)

    refused(sign_up(inside, "newcomer"), 503, "sign_ups_closed")


def test_signing_out_ends_the_session(browser, learner):
    sign_in(browser, "learner")

    assert browser.post("/api/auth/logout/").status_code == 204
    refused(browser.get("/api/me/"), 401, "not_signed_in")


def test_a_session_request_without_the_csrf_token_is_refused(db, forget_counts, learner):
    strict = APIClient(enforce_csrf_checks=True, REMOTE_ADDR=CALLER)

    refused(sign_in(strict, "learner"), 403, "csrf_failed")

    token = strict.get("/api/auth/csrf/").cookies["cr_csrf"].value
    strict.credentials(HTTP_X_CSRFTOKEN=token)
    assert sign_in(strict, "learner").status_code == 200

    strict.credentials()
    refused(strict.post("/api/auth/logout/"), 403, "csrf_failed")
    strict.credentials(HTTP_X_CSRFTOKEN=strict.cookies["cr_csrf"].value)
    assert strict.post("/api/auth/logout/").status_code == 204


def test_a_csrf_refusal_leaves_the_request_anonymous_rather_than_failing_again_on_each_read(db, learner):
    from django.contrib.auth.models import AnonymousUser
    from django.contrib.sessions.backends.db import SessionStore
    from rest_framework import exceptions
    from rest_framework.request import Request
    from rest_framework.test import APIRequestFactory

    sent = APIRequestFactory(enforce_csrf_checks=True).post("/api/auth/logout/", {}, format="json")
    sent.session, sent.user = SessionStore(), learner
    request = Request(sent, authenticators=[users.SessionAuthentication()])

    with pytest.raises(exceptions.PermissionDenied) as refused:
        request.user

    assert refused.value.get_codes() == "csrf_failed"
    assert isinstance(request.user, AnonymousUser)



@pytest.mark.parametrize("iterations", [1_500_000, 600_000])
def test_passwords_are_stored_as_owasp_s_minimum_argon2id_and_older_pbkdf2_hashes_move_there_on_sign_in(
        browser, learner, iterations):
    accounts = get_user_model().objects.filter(username="learner")
    accounts.update(password=PBKDF2PasswordHasher().encode(PASSWORD, "oldsaltoldsalt", iterations))

    assert sign_in(browser, "learner").status_code == 200
    assert accounts.get().password.startswith("argon2$argon2id$v=19$m=19456,t=2,p=1$")
    assert sign_in(APIClient(REMOTE_ADDR=CALLER), "learner").status_code == 200
