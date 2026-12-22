import json
from pathlib import Path

import pytest
from django.core.exceptions import SuspiciousOperation
from django.db import DataError
from django.test import Client
from django.urls import path
from rest_framework import exceptions, serializers
from rest_framework.test import APIClient

from cr import errors, handler
from cr.urls import handler400, handler403, handler404, handler500, urlpatterns as served
from tests import rounds
from tests.shape import refused


def raising(error):
    def answered(request):
        raise error

    return answered


urlpatterns = [*served, path("broken/", raising(RuntimeError("a bug"))),
               path("suspicious/", raising(SuspiciousOperation("a bad host")))]

JSON = "application/json"


@pytest.mark.parametrize("who,method,asked,body,status,code", [
    ("nobody", "GET", "/api/nowhere/", None, 404, "not_found"),
    ("nobody", "GET", "/api/me", None, 404, "not_found"),
    ("nobody", "GET", "/broken/", None, 500, "server_error"),
    ("nobody", "GET", "/suspicious/", None, 400, "invalid"),
    ("nobody", "GET", "/api/auth/login/", None, 405, "method_not_allowed"),
    ("nobody", "GET", "/api/me/", None, 401, "not_signed_in"),
    ("nobody", "POST", "/api/auth/login/", (JSON, "{not json"), 400, "malformed"),
    ("nobody", "POST", "/api/auth/login/", ("application/x-www-form-urlencoded", "username=a"), 415,
     "unsupported_media_type"),
    ("nobody", "POST", "/api/auth/login/", (JSON, "{}"), 400, "required"),
    ("learner", "GET", "/api/staff/users/", None, 403, "not_staff"),
    ("staff", "GET", "/api/rounds/{round}/events/?after=x", None, 400, "invalid"),
    ("staff", "GET", "/api/rounds/999/events/", None, 404, "unknown_round"),
])
def test_every_kind_of_refusal_answers_in_the_one_error_shape(
        settings, staff, make_user, who, method, asked, body, status, code):
    settings.ROOT_URLCONF = __name__
    client = APIClient(raise_request_exception=False)
    if who != "nobody":
        client.force_authenticate({"staff": staff, "learner": make_user("plain")}[who])
    kind, text = body or (None, None)
    if "{round}" in asked:
        asked = asked.format(round=rounds.opened(rounds.problem()).pk)

    refused(client.generic(method, asked, text or "", content_type=kind or JSON), status, code)


@pytest.mark.django_db
@pytest.mark.parametrize("asked", ["login", "logout", "signup"])
def test_a_browser_s_post_without_its_csrf_token_is_refused(asked):
    client = Client(enforce_csrf_checks=True)

    refused(client.post(f"/api/auth/{asked}/", {"username": "operator", "password": "x"}, content_type=JSON), 403,
            "csrf_failed")


def test_an_error_raised_anywhere_answers_with_its_own_status_and_code():
    raised = [(kind(code=code), kind.status, code) for kind in errors.KINDS for code in kind.codes] + [
        (ValueError("bad"), 400, "invalid"),
        (DataError("unsupported Unicode escape sequence"), 400, "invalid"),
        (PermissionError("no"), 403, "not_a_player"),
        (exceptions.PermissionDenied(code="not_staff"), 403, "not_staff"),
        (exceptions.PermissionDenied(code="something_else"), 403, "not_a_player"),
    ]

    answers = [handler.handle(error, {}) for error, _, _ in raised]

    assert [(answer.status_code, answer.data) for answer in answers] == [
        (status, {"errors": [{"path": "", "code": code}]}) for _, status, code in raised]


def test_a_throttled_caller_is_told_when_to_ask_again():
    answer = handler.handle(exceptions.Throttled(wait=4.2), {})

    assert (answer.status_code, answer["Retry-After"]) == (429, "5")
    assert answer.data["errors"] == [{"path": "", "code": "too_many", "params": {"retry_after": 5}}]


class Step(serializers.Serializer):
    check = serializers.DictField(child=serializers.DictField(child=serializers.IntegerField()))


class Document(serializers.Serializer):
    title = serializers.CharField()
    steps = Step(many=True)


def test_a_refused_document_names_each_wrong_field_by_its_path():
    document = Document(data={"steps": [{"check": {"params": {"case": 1}}}] * 3 + [{"check": {"params": {"case": "x"}}}]})
    document.is_valid()

    answer = handler.handle(exceptions.ValidationError({**document.errors, "non_field_errors": ["together"]}), {})

    assert answer.status_code == 400
    assert answer.data["errors"] == [
        {"path": "title", "code": "required"}, {"path": "steps[3].check.params.case", "code": "invalid"},
        {"path": "", "code": "invalid"}]


def test_every_error_code_has_a_korean_line_in_the_console():
    shown = json.loads((Path(__file__).resolve().parents[3] / "strings/console.json").read_text(encoding="utf-8"))

    assert [code for code in sorted(errors.CODES) if not shown.get(f"error.{code}")] == []
