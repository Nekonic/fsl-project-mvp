import pytest
import requests
from django.contrib.auth import get_user_model

from cr.config import SIGN_UP_FROM, SIGN_UP_FROM_ANYWHERE, sign_up_from, turnstile as turnstile_config
from tests.conftest import CALLER
from tests.shape import refused
from users import turnstile

STRONG = "violet-harbour-1187"
KEYS = {"CR_TURNSTILE_SITE_KEY": "site-placeholder", "CR_TURNSTILE_SECRET": "secret-placeholder"}


@pytest.fixture
def turnstile_on(monkeypatch):
    for name, value in KEYS.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def verified(monkeypatch):
    asked = []

    def answer(said):
        def siteverify(fields):
            asked.append(fields)
            if isinstance(said, Exception):
                raise said
            return said
        monkeypatch.setattr(turnstile, "siteverify", siteverify)
        return asked
    return answer


def sign_up(browser, username, token=None):
    body = {"email": f"{username}@example.com", "username": username, "password": STRONG}
    if token is not None:
        body["turnstile"] = token
    return browser.post("/api/auth/signup/", body, format="json")


def test_with_no_keys_turnstile_is_off_and_sign_up_stays_internal(browser, inside, monkeypatch, verified):
    for name in KEYS:
        monkeypatch.delenv(name, raising=False)
    asked = verified({"success": False})

    assert browser.get("/api/auth/signup/").json() == {"turnstile_site_key": ""}
    assert sign_up(inside, "newcomer").status_code == 201
    refused(sign_up(browser, "outsider"), 403, "sign_up_internal_only")
    assert asked == []


def test_one_key_alone_leaves_it_off():
    assert not turnstile_config({"CR_TURNSTILE_SITE_KEY": "site-placeholder"}).on
    assert not turnstile_config({"CR_TURNSTILE_SECRET": "secret-placeholder"}).on


def test_the_site_key_is_read_by_anyone_and_the_secret_never(browser, turnstile_on):
    answer = browser.get("/api/auth/signup/")

    assert answer.status_code == 200 and answer.json() == {"turnstile_site_key": "site-placeholder"}
    assert "secret-placeholder" not in answer.content.decode()


def test_a_passed_token_signs_up_from_outside_and_is_checked_with_the_caller_s_address(
        browser, turnstile_on, verified):
    asked = verified({"success": True, "hostname": "testserver", "action": turnstile.ACTION})

    answer = sign_up(browser, "outsider", "token-placeholder")

    assert answer.status_code == 201 and answer.json() == {"user": "outsider", "approved": False}
    assert asked == [{"secret": "secret-placeholder", "response": "token-placeholder", "remoteip": CALLER}]


@pytest.mark.parametrize("token", [None, ""])
def test_a_missing_token_is_refused_without_asking_cloudflare(browser, turnstile_on, verified, token):
    asked = verified({"success": True, "hostname": "testserver"})

    refused(sign_up(browser, "outsider", token), 400, "turnstile_failed", path="turnstile")
    assert asked == [] and not get_user_model().objects.filter(username="outsider").exists()


@pytest.mark.parametrize("said", [
    {"success": False, "error-codes": ["invalid-input-response"]},
    {"success": True, "hostname": "elsewhere.example"},
    {"success": True, "hostname": "testserver", "action": "login"},
    {"success": "true", "hostname": "testserver"},
    ["not", "an", "object"],
])
def test_a_token_cloudflare_does_not_pass_for_this_host_and_action_is_refused(browser, turnstile_on, verified, said):
    verified(said)

    refused(sign_up(browser, "outsider", "token-placeholder"), 400, "turnstile_failed", path="turnstile")
    assert not get_user_model().objects.filter(username="outsider").exists()


@pytest.mark.parametrize("failure", [requests.Timeout("slow"), requests.ConnectionError("down"), ValueError("not json")])
def test_a_failed_verify_call_refuses_the_sign_up(browser, turnstile_on, verified, failure):
    verified(failure)

    refused(sign_up(browser, "outsider", "token-placeholder"), 503, "turnstile_unavailable")
    assert not get_user_model().objects.filter(username="outsider").exists()


def test_the_verify_call_is_a_short_post_to_cloudflare(monkeypatch):
    sent = {}

    class Answer:
        def raise_for_status(self):
            return None

        def json(self):
            return {"success": True}

    def post(url, data, timeout):
        sent.update(url=url, data=data, timeout=timeout)
        return Answer()

    monkeypatch.setattr(turnstile.requests, "post", post)

    assert turnstile.siteverify({"secret": "s", "response": "r"}) == {"success": True}
    assert sent == {"url": "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                    "data": {"secret": "s", "response": "r"}, "timeout": turnstile.WAIT_SECONDS}
    assert turnstile.WAIT_SECONDS <= 10


def test_a_staff_session_signs_up_an_account_without_a_token(make_user, turnstile_on, verified, forget_counts):
    from rest_framework.test import APIClient

    from tests.conftest import INSIDE_CALLER, PASSWORD
    asked = verified({"success": False})
    make_user("operator", staff=True)
    staff = APIClient(REMOTE_ADDR=INSIDE_CALLER)
    staff.post("/api/auth/login/", {"username": "operator", "password": PASSWORD}, format="json")

    assert sign_up(staff, "acceptance-one").status_code == 201
    assert asked == []


def test_turnstile_opens_sign_up_to_every_address_unless_the_networks_are_named():
    assert sign_up_from({}) == SIGN_UP_FROM
    assert sign_up_from(KEYS) == SIGN_UP_FROM_ANYWHERE
    assert sign_up_from({**KEYS, "CR_SIGNUP_FROM": "192.168.2.0/24"}) == ("192.168.2.0/24",)
