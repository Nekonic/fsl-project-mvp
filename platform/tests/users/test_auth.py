import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import PBKDF2PasswordHasher
from rest_framework.test import APIClient

from cr.config import SIGN_UP_FROM, SIGN_UP_FROM_ANYWHERE, sign_up_from
from tests.conftest import CALLER, PASSWORD
from tests.shape import refused
from users import accounts

STRONG = "violet-harbour-1187"


def sign_in(browser, username, password=PASSWORD):
    return browser.post("/api/auth/login/", {"username": username, "password": password}, format="json")


def sign_up(browser, username, password=STRONG, email=None):
    return browser.post("/api/auth/signup/", {"email": email or f"{username}@example.com", "username": username,
                                              "password": password}, format="json")


def test_a_session_is_the_account_that_signed_in_until_it_signs_out(browser, learner, staff):
    signed_in = sign_in(browser, "learner")

    assert signed_in.json() == {"user": "learner", "is_staff": False, "approved": True, "must_change_password": False,
                                "pending_accounts": None}
    assert browser.get("/api/me/").json() == signed_in.json()
    assert browser.post("/api/auth/logout/").status_code == 204
    refused(browser.get("/api/me/"), 401, "not_signed_in")
    assert sign_in(browser, "operator").json()["is_staff"] is True


@pytest.mark.parametrize("username, password, status, code", [
    ("learner", "wrong-password-0", 401, "wrong_credentials"), ("nobody", PASSWORD, 401, "wrong_credentials"),
    ("waiting", PASSWORD, 403, "account_pending"), ("waiting", "wrong-password-0", 401, "wrong_credentials"),
    ("disabled", PASSWORD, 403, "account_disabled"), ("disabled", "wrong-password-0", 401, "wrong_credentials"),
])
def test_a_refused_sign_in_tells_an_account_s_state_only_to_whom_knows_its_password(browser, make_user, staff, learner, username, password,
                                                                                    status, code):
    make_user("waiting", active=False)
    make_user("disabled")
    accounts.disable("disabled", by=staff)

    refused(sign_in(browser, username, password), status, code)


def test_a_sign_up_waits_counted_for_staff_until_they_approve_it_and_only_then_can_sign_in(browser, inside, staff, make_user):
    make_user("disabled")
    accounts.disable("disabled", by=staff)
    signed_up = sign_up(inside, "newcomer", email="first@example.com")
    sign_up(inside, "other")
    desk = APIClient()
    desk.force_authenticate(staff)

    def counted():
        return desk.get("/api/me/").json()["pending_accounts"]

    assert counted() == 2
    assert (signed_up.status_code, signed_up.json()) == (201, {"user": "newcomer", "approved": False})
    refused(sign_in(browser, "newcomer", STRONG), 403, "account_pending")
    approved = desk.post("/api/staff/users/newcomer/approve/").json()
    assert (approved["approved"], approved["email"], counted()) == (True, "first@example.com", 1)
    assert sign_in(browser, "newcomer", STRONG).status_code == 200
    refused(sign_in(browser, "other", STRONG), 403, "account_pending")


@pytest.mark.parametrize("given, path, code, params", [
    ({"username": "LEARNER"}, "username", "username_taken", None), ({"username": "two words"}, "username", "invalid", None),
    ({"password": "1234"}, "password", "password_too_short", {"min_length": 8}),
    ({"password": "1234"}, "password", "password_entirely_numeric", None), ({"email": "not-an-address"}, "email", "invalid", None),
    ({"username": None}, "username", "required", None), ({"password": None}, "password", "required", None),
    ({"email": None}, "email", "required", None),
])
def test_a_sign_up_is_refused_by_the_field_that_breaks_a_rule(inside, learner, given, path, code, params):
    body = {"email": "new@example.com", "username": "newcomer", "password": STRONG} | given

    found = refused(inside.post("/api/auth/signup/", {key: value for key, value in body.items() if value is not None}, format="json"),
                    400, code, path=path)

    assert params is None or found["params"] == params


def test_a_taken_email_gets_the_answers_a_new_one_gets_and_creates_nothing(inside):
    accepted = sign_up(inside, "first", email="first@example.com")
    taken = sign_up(inside, "second", email="FIRST@example.com")

    assert (taken.status_code, taken.json()) == (accepted.status_code, {**accepted.json(), "user": "second"})
    assert sign_up(inside, "second", "1234", email="first@example.com").json() == sign_up(inside, "third", "1234").json()
    assert list(get_user_model().objects.exclude(username="admin").values_list("username", flat=True)) == ["first"]


def test_one_network_signs_up_at_most_forty_times_an_hour_and_a_refused_sign_up_does_not_count(db, forget_counts, monkeypatch):
    monkeypatch.setenv("CR_SIGNUP_FROM", "2001:db8::/32")

    def from_home(number, *given, **named):
        return sign_up(APIClient(REMOTE_ADDR=f"2001:db8:1:2:{number:x}::1"), *given, **named)

    for number in range(6):
        refused(from_home(number, "typo", "1234"), 400, "password_too_short")
    for number in range(40):
        assert from_home(number, f"newcomer{number}", email="taken@example.com").status_code == 201

    throttled = from_home(41, "one-too-many")
    refused(throttled, 429, "sign_ups_throttled")
    assert throttled["Retry-After"] == "3600" and not get_user_model().objects.filter(username="one-too-many").exists()
    assert sign_up(APIClient(REMOTE_ADDR="2001:db8:1:3::1"), "next-door").status_code == 201


def test_sign_up_closes_while_too_many_accounts_wait(inside, make_user, monkeypatch):
    monkeypatch.setattr(accounts, "PENDING_AT_MOST", 2)
    make_user("waiting", active=False)

    assert sign_up(inside, "last").status_code == 201
    refused(sign_up(inside, "newcomer"), 503, "sign_ups_closed")


def test_only_the_club_s_networks_sign_up_unless_others_are_named_or_turnstile_checks_each(browser, inside, monkeypatch):
    keys = {"CR_TURNSTILE_SITE_KEY": "site-placeholder", "CR_TURNSTILE_SECRET": "secret-placeholder"}

    refused(sign_up(browser, "outsider"), 403, "sign_up_internal_only")
    assert sign_up(inside, "newcomer").status_code == 201
    monkeypatch.setenv("CR_SIGNUP_FROM", "192.168.2.0/24")
    refused(sign_up(inside, "another"), 403, "sign_up_internal_only")
    assert (sign_up_from({}), sign_up_from(keys)) == (SIGN_UP_FROM, SIGN_UP_FROM_ANYWHERE)
    assert sign_up_from({**keys, "CR_SIGNUP_FROM": "192.168.2.0/24"}) == ("192.168.2.0/24",)


def test_a_session_s_requests_are_taken_only_with_the_csrf_token(db, forget_counts, learner):
    strict = APIClient(enforce_csrf_checks=True, REMOTE_ADDR=CALLER)

    refused(sign_in(strict, "learner"), 403, "csrf_failed")
    issued = strict.get("/api/auth/csrf/").cookies["cr_csrf"]
    strict.credentials(HTTP_X_CSRFTOKEN=issued.value)
    assert sign_in(strict, "learner").status_code == 200 and not issued["httponly"]
    strict.credentials()
    refused(strict.post("/api/auth/logout/"), 403, "csrf_failed")
    strict.credentials(HTTP_X_CSRFTOKEN=strict.cookies["cr_csrf"].value)
    assert strict.post("/api/auth/logout/").status_code == 204


def test_passwords_are_stored_as_owasp_s_minimum_argon2id_and_an_older_hash_moves_there_on_sign_in(browser, learner, settings):
    settings.PASSWORD_HASHERS = settings.PASSWORD_HASHERS[1:]
    held = get_user_model().objects.filter(username="learner")
    held.update(password=PBKDF2PasswordHasher().encode(PASSWORD, "oldsaltoldsalt", 1000))

    assert sign_in(browser, "learner").status_code == 200
    assert held.get().password.startswith("argon2$argon2id$v=19$m=19456,t=2,p=1$")
    assert sign_in(browser, "learner").status_code == 200
