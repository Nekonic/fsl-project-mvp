import re

import pytest
from django.core.management import call_command

from cr.config import configured
from sandbox import vpn as tunnel
from tests.shape import refused
from training.round import auth
from users.models import VpnProfile


@pytest.fixture(autouse=True)
def tunnels(monkeypatch, tmp_path):
    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))


@pytest.fixture
def other(make_user):
    return VpnProfile.objects.create(user=make_user("other"), address="10.200.0.200", port=51900, attached_address="192.168.7.4")


def private_key(issued):
    return re.search(r"^PrivateKey = (\S+)$", issued["profile"], re.M)[1]


def test_a_tunnel_s_private_key_is_shown_once_and_a_new_issue_replaces_the_key_not_the_tunnel(as_learner, learner, other):
    issued = as_learner.post("/api/vpn/profile/").json()
    stored = VpnProfile.objects.get(user=learner)
    read = as_learner.get("/api/vpn/profile/").json()
    again = as_learner.post("/api/vpn/profile/").json()
    replaced = VpnProfile.objects.get(user=learner)

    key = private_key(issued)
    assert key not in {stored.public_key, stored.server_public_key, stored.server_private_key} and key not in str(read)
    assert (read["public_key"], read["targets"], read["attached_round"]) == (stored.public_key, [], None)
    assert private_key(again) != key and replaced.public_key == again["public_key"] != stored.public_key
    assert (replaced.pk, replaced.port, replaced.address) == (stored.pk, stored.port, stored.address)
    assert stored.port != other.port and VpnProfile.objects.count() == 2


@pytest.mark.parametrize("named, browsed, host", [
    ("direct.example", "range.example", "direct.example"), ("direct.example", "10.20.0.12:8000", "10.20.0.12"),
    ("", "range.example", "range.example")])
def test_a_learner_s_own_pc_is_sent_to_the_direct_name_from_the_public_address_and_from_inside_to_the_one_it_browses(
        as_learner, settings, named, browsed, host):
    settings.PUBLIC_HOST, settings.JUMP_HOST, settings.ALLOWED_HOSTS = "range.example", named, ["*"]

    answer = as_learner.post("/api/vpn/profile/", HTTP_HOST=browsed)

    issued = answer.json()
    assert issued["endpoint"] == f"{host}:{issued['port']}" and f"Endpoint = {issued['endpoint']}\n" in issued["profile"]
    assert auth.with_jump_host(answer.wsgi_request, {"ssh": {"port": 2222}})["ssh"] == {"host": host, "port": 2222}


def test_an_account_revokes_its_own_tunnel_and_with_none_reads_and_revokes_nothing(as_learner, other):
    as_learner.post("/api/vpn/profile/")

    answers = [getattr(as_learner, method)("/api/vpn/profile/") for method in ("delete", "delete", "get")]

    assert [(answer.status_code, answer.content) for answer in answers] == [(204, b"")] * 3
    assert list(VpnProfile.objects.all()) == [other]


def test_staff_list_the_tunnels_and_revoke_one_by_its_username(as_staff, learner, other):
    VpnProfile.objects.create(user=learner, address="10.200.0.201", port=51901)

    assert [row["username"] for row in as_staff.get("/api/vpn/profiles/").json()] == ["other", "learner"]
    assert [as_staff.delete("/api/staff/users/learner/vpn/").status_code for _ in range(2)] == [204, 204]
    assert list(VpnProfile.objects.all()) == [other]
    refused(as_staff.delete("/api/staff/users/nobody/vpn/"), 404, "unknown_user")


def test_the_relay_starts_from_the_tunnels_the_store_says_are_attached(other, learner, monkeypatch):
    VpnProfile.objects.create(user=learner, address="10.200.0.201", port=51901)
    relayed = []
    monkeypatch.setattr(tunnel, "relay", lambda: relayed.append(tunnel.read_port_map(configured().vpn)))

    call_command("vpn_relay")

    assert relayed == [{51900: "192.168.7.4"}]
