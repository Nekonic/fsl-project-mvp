import re

import pytest

from tests.shape import refused
from users.models import VpnProfile


@pytest.fixture(autouse=True)
def tunnels(monkeypatch, tmp_path):
    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))


def private_key(text: str) -> str:
    return re.search(r"^PrivateKey = (\S+)$", text, re.M)[1]


def test_an_issue_returns_the_private_key_once_stores_only_public_keys_and_a_reissue_replaces_it(as_learner, learner):
    first = as_learner.post("/api/vpn/profile/")
    assert first.status_code == 201, first.content
    key = private_key(first.json()["profile"])
    stored = VpnProfile.objects.get(user=learner)
    read = as_learner.get("/api/vpn/profile/").json()

    assert key not in {stored.public_key, stored.server_public_key, stored.server_private_key}
    assert "profile" not in read and key not in str(read)
    assert read["public_key"] == stored.public_key and read["attached_round"] is None

    second = as_learner.post("/api/vpn/profile/").json()
    again = VpnProfile.objects.get(user=learner)

    assert private_key(second["profile"]) != key
    assert (again.public_key, again.server_public_key) != (stored.public_key, stored.server_public_key)
    assert (again.pk, again.port, again.address) == (stored.pk, stored.port, stored.address)
    assert VpnProfile.objects.count() == 1


def test_an_account_with_no_profile_reads_no_content_rather_than_an_error(as_learner):
    answer = as_learner.get("/api/vpn/profile/")

    assert answer.status_code == 204 and not answer.content


def test_a_profile_attached_to_no_round_lists_no_target_and_no_hosts_line(as_learner):
    as_learner.post("/api/vpn/profile/")
    read = as_learner.get("/api/vpn/profile/").json()

    assert "hosts" not in read and read["targets"] == []


def test_staff_list_and_revoke_profiles_by_username_with_no_database_id(browser, learner, staff):
    browser.force_authenticate(learner)
    assert browser.post("/api/vpn/profile/").status_code == 201
    browser.force_authenticate(staff)
    as_staff = browser

    listed = as_staff.get("/api/vpn/profiles/").json()
    assert [row["username"] for row in listed] == [learner.username]
    assert "user_id" not in listed[0] and str(learner.pk) not in {str(value) for value in listed[0].values()}

    refused(as_staff.delete("/api/staff/users/nobody/vpn/"), 404, "unknown_user")
    assert as_staff.delete(f"/api/staff/users/{learner.username}/vpn/").status_code == 204
    assert not VpnProfile.objects.exists()


def test_revoking_with_no_profile_answers_no_content_each_time(as_learner):
    as_learner.post("/api/vpn/profile/")
    assert as_learner.delete("/api/vpn/profile/").status_code == 204

    again = as_learner.delete("/api/vpn/profile/")

    assert again.status_code == 204 and not again.content
    assert not VpnProfile.objects.exists()


def test_staff_revoking_an_account_with_no_profile_answers_no_content(browser, learner, staff):
    browser.force_authenticate(staff)

    answer = browser.delete(f"/api/staff/users/{learner.username}/vpn/")

    assert answer.status_code == 204 and not answer.content
