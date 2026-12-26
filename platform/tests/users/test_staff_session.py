from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.management import CommandError, call_command
from django.utils import timezone

from bots import signin
from users.models import PasswordChangeRequired


def printed():
    said = StringIO()
    call_command("staff_session", stdout=said)
    return said.getvalue().strip()


def test_bin_cloud_s_session_is_a_staff_account_s_for_an_hour_and_needs_no_password(client, learner, staff, settings):
    client.cookies[settings.SESSION_COOKIE_NAME] = printed()

    answered = client.get("/api/me/").json()

    assert signin.SESSION_COOKIE == settings.SESSION_COOKIE_NAME
    assert (answered["user"], answered["is_staff"]) == ("operator", True)
    [held] = Session.objects.all()
    assert 3500 < (held.expire_date - timezone.now()).total_seconds() <= 3600


def test_a_staff_account_that_may_not_sign_in_gives_no_session(staff):
    users = get_user_model().objects
    users.filter(pk=staff.pk).update(is_active=False)
    waiting = users.create_user("staff", password="x", is_staff=True)
    PasswordChangeRequired.objects.create(user=waiting)

    with pytest.raises(CommandError, match="no active staff account"):
        printed()
