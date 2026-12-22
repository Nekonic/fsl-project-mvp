from pathlib import Path

import pytest
import yaml
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from tests.conftest import CALLER, PASSWORD
from tests.shape import refused
from users.models import VpnProfile

SCHEMA = Path(__file__).resolve().parents[3] / "openapi" / "schema.yaml"


def signed_in(username):
    browser = APIClient(REMOTE_ADDR=CALLER)
    assert browser.login(username=username, password=PASSWORD)
    return browser


def listed(desk):
    return [(account["username"], account["approved"], account["disabled"]) for account in desk.get("/api/staff/users/").json()
            if account["username"] != "admin"]


def test_every_staff_route_refuses_a_learner_and_a_stranger(learner):
    as_learner = APIClient()
    as_learner.force_authenticate(learner)
    routes = [(method, path.format(username="learner", block_id=1, problem_id=1, wargame_id="w1"))
              for path, item in yaml.safe_load(SCHEMA.read_text())["paths"].items()
              for method, operation in item.items() if "staff" in operation["tags"]]

    for method, path in routes:
        refused(as_learner.generic(method.upper(), path), 403, "not_staff")
        refused(APIClient().generic(method.upper(), path), 401, "not_signed_in")
    assert len(routes) > 25


def test_a_disabled_account_loses_its_session_at_once_until_staff_approve_it_again(as_staff, make_user, learner):
    make_user("waiting", active=False)
    browser, desk = signed_in("learner"), signed_in("operator")

    as_staff.post("/api/staff/users/learner/disable/")

    assert listed(as_staff) == [("waiting", False, False), ("learner", False, True), ("operator", True, False)]
    refused(browser.get("/api/me/"), 401, "not_signed_in")
    assert desk.get("/api/me/").status_code == 200
    as_staff.post("/api/staff/users/waiting/approve/")
    assert listed(as_staff) == [("learner", False, True), ("waiting", True, False), ("operator", True, False)]
    as_staff.post("/api/staff/users/learner/approve/")
    assert ("learner", True, False) in listed(as_staff)
    assert browser.login(username="learner", password=PASSWORD)


@pytest.mark.parametrize("username", ["waiting", "learner", "disabled"])
def test_a_deleted_account_is_gone_with_its_sessions_and_its_tunnel(as_staff, learner, make_user, username):
    make_user("waiting", active=False)
    make_user("disabled")
    as_staff.post("/api/staff/users/disabled/disable/")
    browser = signed_in("learner")
    for number, name in enumerate(("waiting", "learner", "disabled")):
        VpnProfile.objects.create(user=get_user_model().objects.get(username=name), address=f"10.200.0.{number}", port=51900 + number)

    assert as_staff.delete(f"/api/staff/users/{username}/").status_code == 204

    left = {"waiting", "learner", "disabled"} - {username}
    assert {name for name, *_ in listed(as_staff)} == {"operator", *left}
    assert set(VpnProfile.objects.values_list("user__username", flat=True)) == left
    assert (browser.get("/api/me/").status_code == 200) is (username != "learner")


@pytest.mark.parametrize("method, route", [("post", "disable/"), ("delete", "")])
def test_staff_cannot_close_their_own_account(as_staff, method, route):
    refused(getattr(as_staff, method)(f"/api/staff/users/operator/{route}"), 409, "own_account")

    assert get_user_model().objects.filter(username="operator", is_active=True).exists()


@pytest.mark.parametrize("method, route", [("post", "approve/"), ("post", "disable/"), ("delete", "")])
def test_an_account_that_does_not_exist_is_not_found(as_staff, method, route):
    refused(getattr(as_staff, method)(f"/api/staff/users/nobody/{route}"), 404, "unknown_user")


def test_a_learner_reads_the_approved_usernames_and_nothing_else(as_learner, make_user):
    make_user("waiting", active=False)
    make_user("blue")

    names = [account for account in as_learner.get("/api/accounts/").json() if account != {"username": "admin"}]

    assert names == [{"username": "blue"}, {"username": "learner"}]
