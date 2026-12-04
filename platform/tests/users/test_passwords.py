import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from tests.conftest import CALLER, PASSWORD
from tests.shape import refused
from users import blocks

NEW = "violet-harbour-1187"
WRONG = "wrong-password-0"


def signed_in(username, password=PASSWORD):
    browser = APIClient(REMOTE_ADDR=CALLER)
    answer = browser.post("/api/auth/login/", {"username": username, "password": password}, format="json")
    assert answer.status_code == 200
    assert answer.json() == browser.get("/api/me/").json()
    return browser


def change(browser, current=PASSWORD, new=NEW):
    return browser.post("/api/auth/password/", {"current_password": current, "new_password": new}, format="json")


def reset(desk, username):
    return desk.post(f"/api/staff/users/{username}/password/")


def test_an_account_changes_its_own_password_and_signs_in_with_the_new_one(learner, forget_counts):
    browser = signed_in("learner")

    assert change(browser).status_code == 200
    assert browser.get("/api/me/").status_code == 200
    signed_in("learner", NEW)
    refused(APIClient(REMOTE_ADDR=CALLER).post("/api/auth/login/", {"username": "learner", "password": PASSWORD},
                                               format="json"), 401, "wrong_credentials")


def test_changing_the_password_ends_every_other_session_of_the_account(learner, forget_counts):
    elsewhere = signed_in("learner")
    browser = signed_in("learner")

    assert change(browser).status_code == 200

    refused(elsewhere.get("/api/me/"), 401, "not_signed_in")
    assert browser.get("/api/me/").json()["user"] == "learner"


def test_a_wrong_current_password_is_refused_and_nothing_changes(learner, forget_counts):
    browser = signed_in("learner")

    refused(change(browser, current=WRONG), 400, "wrong_password", path="current_password")

    assert get_user_model().objects.get(username="learner").check_password(PASSWORD)


def test_a_weak_new_password_names_the_rule_it_breaks(learner, forget_counts):
    browser = signed_in("learner")

    found = refused(change(browser, new="1234"), 400, "password_too_short", path="new_password")
    refused(change(browser, new="1234"), 400, "password_entirely_numeric", path="new_password")
    refused(change(browser, new="learner1"), 400, "password_too_similar", path="new_password")
    assert found["params"] == {"min_length": 8}


def test_wrong_current_passwords_block_the_address_like_failed_sign_ins(learner, forget_counts):
    browser = signed_in("learner")
    limit = blocks.TIERS["learner"]["failures"]

    answers = [change(browser, current=WRONG) for _ in range(limit)]

    assert answers[-2].status_code == 400
    refused(answers[-1], 429, "sign_in_blocked")
    refused(change(browser), 429, "sign_in_blocked")


def test_a_stranger_cannot_change_a_password(db, forget_counts):
    refused(change(APIClient(REMOTE_ADDR=CALLER)), 401, "not_signed_in")


def test_staff_reset_a_learner_s_password_and_see_it_once(as_staff, learner):
    answer = reset(as_staff, "learner")

    assert answer.status_code == 200 and answer["Cache-Control"] == "no-store"
    issued = answer.json()
    assert set(issued) == {"username", "temporary_password"} and issued["username"] == "learner"
    held = get_user_model().objects.get(username="learner")
    assert held.check_password(issued["temporary_password"]) and issued["temporary_password"] not in held.password
    assert issued["temporary_password"] not in as_staff.get("/api/staff/users/").content.decode()
    assert reset(as_staff, "learner").json()["temporary_password"] != issued["temporary_password"]


def test_a_reset_ends_the_learner_s_sessions(as_staff, learner):
    browser = signed_in("learner")

    reset(as_staff, "learner")

    refused(browser.get("/api/me/"), 401, "not_signed_in")


def test_after_a_reset_the_learner_must_change_the_password_before_anything_else(as_staff, learner):
    temporary = reset(as_staff, "learner").json()["temporary_password"]
    browser = signed_in("learner", temporary)

    assert browser.get("/api/me/").json()["must_change_password"] is True
    refused(browser.get("/api/rounds/"), 403, "password_change_required")
    refused(browser.get("/api/vpn/profile/"), 403, "password_change_required")

    changed = change(browser, current=temporary)

    assert changed.status_code == 200
    assert changed.json() == {"user": "learner", "is_staff": False, "approved": True, "must_change_password": False}
    assert browser.get("/api/me/").json()["must_change_password"] is False
    assert browser.get("/api/vpn/profile/").status_code == 204


def test_a_learner_cannot_reset_a_password(as_learner, make_user):
    make_user("other")

    refused(reset(as_learner, "other"), 403, "not_staff")


@pytest.mark.parametrize("username", ["operator", "colleague"])
def test_staff_cannot_reset_a_staff_account_through_the_reset(as_staff, make_user, username):
    make_user("colleague", staff=True)

    refused(reset(as_staff, username), 409, "staff_account")
    assert get_user_model().objects.get(username=username).check_password(PASSWORD)


def test_resetting_an_unknown_account_is_not_found(as_staff):
    refused(reset(as_staff, "nobody"), 404, "unknown_user")
