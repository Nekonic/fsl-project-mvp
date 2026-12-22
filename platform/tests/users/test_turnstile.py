from types import SimpleNamespace

import pytest
import requests
from django.contrib.auth import get_user_model

from tests.conftest import CALLER, PASSWORD
from tests.shape import refused
from users import blocks, turnstile

ASKED = ("https://challenges.cloudflare.com/turnstile/v0/siteverify",
         {"secret": "secret-placeholder", "response": "token-placeholder", "remoteip": CALLER})


@pytest.fixture
def turnstile_on(monkeypatch):
    monkeypatch.setenv("CR_TURNSTILE_SITE_KEY", "site-placeholder")
    monkeypatch.setenv("CR_TURNSTILE_SECRET", "secret-placeholder")


@pytest.fixture
def cloudflare(monkeypatch):
    asked = []

    def answers(said):
        def post(url, data, timeout):
            assert timeout <= 10
            asked.append((url, data))
            if isinstance(said, Exception):
                raise said
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: said)
        monkeypatch.setattr(turnstile.requests, "post", post)
        return asked
    return answers


def passed(action):
    return {"success": True, "hostname": "testserver", "action": action}


def sign_up(browser, token=""):
    return browser.post("/api/auth/signup/", {"email": "new@example.com", "username": "newcomer", "password": "violet-harbour-1187",
                                              "turnstile": token}, format="json")


def sign_in(browser, username="operator", token="", address=CALLER):
    return browser.post("/api/auth/login/", {"username": username, "password": PASSWORD, "turnstile": token}, format="json",
                        REMOTE_ADDR=address)


@pytest.fixture
def guessed(staff, learner, monkeypatch):
    monkeypatch.setattr(blocks, "challenged", lambda username: username == "operator")


def test_a_passed_token_signs_up_from_any_address_and_the_page_learns_the_site_key_alone(browser, turnstile_on, cloudflare):
    asked = cloudflare(passed("signup"))

    assert browser.get("/api/auth/signup/").json() == {"turnstile_site_key": "site-placeholder"}
    assert sign_up(browser, "token-placeholder").status_code == 201
    assert asked == [ASKED]


@pytest.mark.parametrize("missing", ["CR_TURNSTILE_SITE_KEY", "CR_TURNSTILE_SECRET"])
def test_with_one_key_missing_nothing_is_challenged(browser, inside, guessed, turnstile_on, cloudflare, monkeypatch, missing):
    monkeypatch.delenv(missing)
    asked = cloudflare({"success": False})

    assert browser.get("/api/auth/signup/").json() == {"turnstile_site_key": ""}
    assert (sign_up(inside).status_code, sign_in(browser).status_code, asked) == (201, 200, [])


@pytest.mark.parametrize("said, status, code", [
    ({"success": False}, 400, "turnstile_failed"), ({**passed("signup"), "hostname": "elsewhere.example"}, 400, "turnstile_failed"),
    (passed("signin"), 400, "turnstile_failed"), ({**passed("signup"), "success": "true"}, 400, "turnstile_failed"),
    (["not", "an", "object"], 400, "turnstile_failed"), (requests.Timeout("slow"), 503, "turnstile_unavailable"),
    (ValueError("not json"), 503, "turnstile_unavailable"),
])
def test_a_sign_up_cloudflare_does_not_pass_for_this_site_and_action_creates_nothing(browser, turnstile_on, cloudflare, said, status, code):
    cloudflare(said)

    refused(sign_up(browser, "token-placeholder"), status, code)
    assert not get_user_model().objects.filter(username="newcomer").exists()


def test_a_sign_up_with_no_token_is_refused_unasked_but_for_staff(browser, staff, turnstile_on, cloudflare):
    asked = cloudflare(passed("signup"))

    refused(sign_up(browser), 400, "turnstile_failed", path="turnstile")
    browser.force_authenticate(staff)
    assert sign_up(browser).status_code == 201 and asked == []


def test_a_guessed_username_signs_in_only_with_a_token_passed_for_signing_in(browser, guessed, turnstile_on, cloudflare):
    asked = cloudflare(passed("signin"))

    refused(sign_in(browser), 400, "turnstile_required", path="turnstile")
    assert sign_in(browser, "learner").status_code == sign_in(browser, address="127.0.0.1").status_code == 200 and asked == []
    assert sign_in(browser, token="token-placeholder").status_code == 200 and asked == [ASKED]
    cloudflare(passed("signup"))
    refused(sign_in(browser, token="token-placeholder"), 400, "turnstile_failed", path="turnstile")
