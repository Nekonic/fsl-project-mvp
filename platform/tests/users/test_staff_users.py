from rest_framework.test import APIClient

from tests.conftest import CALLER, PASSWORD
from tests.shape import refused


def test_staff_list_accounts_with_the_waiting_ones_first(as_staff, make_user):
    make_user("waiting", active=False)

    listed = as_staff.get("/api/staff/users/").json()

    assert listed[0]["username"] == "waiting" and listed[0]["approved"] is False
    assert {"operator", "waiting"} <= {account["username"] for account in listed}
    assert set(listed[0]) == {"username", "email", "approved", "disabled", "is_staff", "joined"}


def test_a_learner_and_a_stranger_are_refused_the_staff_routes(browser, as_learner):
    refused(as_learner.get("/api/staff/users/"), 403, "not_staff")
    refused(APIClient().get("/api/staff/users/"), 401, "not_signed_in")


def test_approving_an_unknown_account_is_not_found(as_staff):
    refused(as_staff.post("/api/staff/users/nobody/approve/"), 404, "unknown_user")


def test_disabling_an_account_ends_its_session_and_its_sign_in(as_staff, learner):
    signed_in = APIClient(REMOTE_ADDR=CALLER)
    assert signed_in.login(username="learner", password=PASSWORD)
    assert signed_in.get("/api/me/").status_code == 200

    assert as_staff.post(f"/api/staff/users/{learner.username}/disable/").json()["approved"] is False

    refused(signed_in.get("/api/me/"), 401, "not_signed_in")
    refused(signed_in.post("/api/auth/login/", {"username": "learner", "password": PASSWORD}, format="json"),
            403, "account_disabled")


def test_a_disabled_account_is_listed_as_disabled_not_as_waiting_until_it_is_approved_again(as_staff, learner,
                                                                                            make_user):
    make_user("waiting", active=False)
    as_staff.post(f"/api/staff/users/{learner.username}/disable/")

    listed = {account["username"]: account for account in as_staff.get("/api/staff/users/").json()}
    again = as_staff.post(f"/api/staff/users/{learner.username}/approve/").json()

    assert (listed["learner"]["disabled"], listed["waiting"]["disabled"]) == (True, False)
    assert (again["approved"], again["disabled"]) == (True, False)


def test_staff_cannot_disable_their_own_account(as_staff, staff):
    refused(as_staff.post(f"/api/staff/users/{staff.username}/disable/"), 409, "own_account")


def test_staff_reject_a_waiting_sign_up_and_it_is_gone_but_an_approved_or_disabled_account_is_not_rejected(
        as_staff, learner, make_user):
    make_user("waiting", active=False)
    make_user("stopped", active=False)
    as_staff.post("/api/staff/users/stopped/disable/")

    answer = as_staff.delete("/api/staff/users/waiting/")

    assert answer.status_code == 204
    assert "waiting" not in {account["username"] for account in as_staff.get("/api/staff/users/").json()}
    refused(as_staff.delete(f"/api/staff/users/{learner.username}/"), 409, "not_pending")
    refused(as_staff.delete("/api/staff/users/stopped/"), 409, "not_pending")
    refused(as_staff.delete("/api/staff/users/nobody/"), 404, "unknown_user")


def test_a_learner_cannot_reject_a_sign_up(as_learner, make_user):
    make_user("waiting", active=False)

    refused(as_learner.delete("/api/staff/users/waiting/"), 403, "not_staff")
