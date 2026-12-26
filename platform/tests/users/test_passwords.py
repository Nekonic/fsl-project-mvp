import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from tests.conftest import CALLER, PASSWORD
from tests.shape import refused
from users.models import SignInCount

NEW = "violet-harbour-1187"


def sign_in(username, password=PASSWORD):
    browser = APIClient(REMOTE_ADDR=CALLER)
    return browser, browser.post("/api/auth/login/", {"username": username, "password": password}, format="json")


def signed_in(username, password=PASSWORD):
    browser, answer = sign_in(username, password)
    assert answer.status_code == 200
    return browser


def change(browser, current=PASSWORD, new=NEW):
    return browser.post("/api/auth/password/", {"current_password": current, "new_password": new}, format="json")


def reset(desk, username):
    return desk.post(f"/api/staff/users/{username}/password/")


def holds(username, password):
    return get_user_model().objects.get(username=username).check_password(password)


def test_a_changed_password_replaces_the_old_one_and_ends_the_account_s_other_sessions(learner, make_user, forget_counts):
    make_user("other")
    elsewhere, browser = signed_in("learner"), signed_in("learner")

    assert change(browser).status_code == 200

    assert browser.get("/api/me/").json()["user"] == "learner"
    refused(elsewhere.get("/api/me/"), 401, "not_signed_in")
    signed_in("learner", NEW)
    refused(sign_in("learner")[1], 401, "wrong_credentials")
    signed_in("other")


@pytest.mark.parametrize("given, path, code", [
    ({"current": "wrong-password-0"}, "current_password", "wrong_password"), ({"new": "1234"}, "new_password", "password_too_short"),
    ({"new": "1234"}, "new_password", "password_entirely_numeric"), ({"new": "learner1"}, "new_password", "password_too_similar"),
])
def test_a_refused_password_change_names_the_rule_and_changes_nothing(learner, forget_counts, given, path, code):
    refused(change(signed_in("learner"), **given), 400, code, path=path)

    assert holds("learner", PASSWORD)


def test_wrong_current_passwords_block_the_address_like_failed_sign_ins(learner, forget_counts):
    browser = signed_in("learner")

    assert [change(browser, current="wrong-password-0").status_code for _ in range(10)] == [400] * 9 + [429]
    refused(change(browser), 429, "sign_in_blocked")


def test_a_stranger_cannot_change_a_password(db, forget_counts):
    refused(change(APIClient(REMOTE_ADDR=CALLER)), 401, "not_signed_in")


def test_a_password_staff_reset_is_shown_once_and_must_be_changed_before_anything_else(as_staff, learner, make_user):
    make_user("other")
    before = signed_in("learner")

    answer = reset(as_staff, "learner")
    issued = answer.json()["temporary_password"]

    assert answer["Cache-Control"] == "no-store" and answer.json()["username"] == "learner"
    assert holds("learner", issued) and holds("other", PASSWORD)
    assert issued not in as_staff.get("/api/staff/users/").content.decode()
    refused(before.get("/api/me/"), 401, "not_signed_in")
    browser = signed_in("learner", issued)
    assert browser.get("/api/me/").json()["must_change_password"] is True
    for asked in ("rounds", "problems", "wargames"):
        refused(browser.get(f"/api/{asked}/"), 403, "password_change_required")
    assert signed_in("other").get("/api/rounds/").status_code == 200
    waiting = signed_in("other", reset(as_staff, "other").json()["temporary_password"])
    assert change(browser, current=issued).json()["must_change_password"] is False
    assert waiting.get("/api/me/").json()["must_change_password"] is True
    assert browser.get("/api/rounds/").status_code == 200
    assert reset(as_staff, "learner").json()["temporary_password"] != issued


def test_an_account_staff_make_signs_in_at_once_with_a_password_shown_once_and_is_no_sign_up(as_staff, forget_counts):
    answer = as_staff.post("/api/staff/users/", {"username": "newcomer", "is_staff": True}, format="json")
    issued = answer.json()["temporary_password"]

    assert (answer.status_code, answer["Cache-Control"]) == (201, "no-store")
    assert set(answer.json()) == {"username", "temporary_password"} and SignInCount.objects.count() == 0
    [listed] = [one for one in as_staff.get("/api/staff/users/").json() if one["username"] == "newcomer"]
    assert (listed["approved"], listed["is_staff"], listed["email"]) == (True, False, "")
    browser = signed_in("newcomer", issued)
    refused(browser.get("/api/rounds/"), 403, "password_change_required")
    assert change(browser, current=issued).json()["must_change_password"] is False
    assert browser.get("/api/rounds/").status_code == 200


@pytest.mark.parametrize("username, code", [("LEARNER", "username_taken"), ("two words", "invalid"), ("", "blank")])
def test_an_account_staff_cannot_make_says_why_and_makes_nothing(as_staff, learner, username, code):
    before = get_user_model().objects.count()

    refused(as_staff.post("/api/staff/users/", {"username": username}, format="json"), 400, code, "username")
    assert get_user_model().objects.count() == before


@pytest.mark.parametrize("username, status, code", [
    ("operator", 409, "staff_account"), ("colleague", 409, "staff_account"), ("nobody", 404, "unknown_user")])
def test_only_a_learner_s_password_is_reset(as_staff, make_user, username, status, code):
    make_user("colleague", staff=True)

    refused(reset(as_staff, username), status, code)
    assert holds("operator", PASSWORD) and holds("colleague", PASSWORD)
