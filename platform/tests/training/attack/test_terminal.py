import pytest

from cr import errors
from sandbox import jump
from testing.fakerange import KALI_MANAGEMENT, RU
from tests import rounds
from tests.training.attack.conftest import url
from training.attack import actions as service
from training.models import Origin, ToolRun
from training.round import lifecycle

pytestmark = pytest.mark.django_db


@pytest.fixture
def shell(cloud, monkeypatch):
    monkeypatch.setattr(lifecycle, "range_of", lambda found: cloud)
    return lambda found, side: lifecycle.terminal_shell(found.pk, side)


def granted(player):
    return jump.granted(player.pk, service.configured().jump)


def test_the_attacker_s_terminal_is_a_key_and_a_web_shell_to_the_learner_account_on_kali(press, attacker, other,
                                                                                         cloud, shell):
    service.terminal(other.round, other)
    with pytest.raises(errors.NotAPlayer):
        shell(attacker.round, "attack")

    answer = press("terminal/", method="get")

    body, grant = answer.json(), granted(attacker)
    ssh = body["ssh"]
    assert (answer.status_code, body["ws_url"]) == (200, f"/vm-terminal/attack/{attacker.round_id}/")
    assert (ssh["host"], ssh["port"], ssh["user"], ssh["target_host"], ssh["target_user"]) == (
        "testserver", 2222, "jump", KALI_MANAGEMENT, "kali")
    assert "PRIVATE KEY" in ssh["private_key"] and ssh["expires_at"] and grant.address == KALI_MANAGEMENT
    assert cloud.box.matching("authorized_keys")[-1].stdin == f"{grant.public_key} {grant.name}\n"
    opened = shell(attacker.round, "attack")
    assert (opened.address, opened.alias, opened.account) == (KALI_MANAGEMENT, KALI_MANAGEMENT, "kali")
    with pytest.raises(errors.NotAPlayer):
        shell(attacker.round, "defence")


def test_a_terminal_opened_before_the_round_has_an_origin_leaves_kali_wearing_one(browser, learner, cloud):
    found = rounds.opened(rounds.problem())
    browser.force_authenticate(rounds.playing(found, "attack", learner).user)

    answer = browser.get(url(found, "terminal/"))

    assert (answer.status_code, answer["X-Origin"], cloud.worn()) == (200, RU, [RU])
    assert Origin.objects.filter(round=found).count() == len(cloud.edge.sets["pool"]) == 3


def test_the_round_s_end_leaves_the_attacker_no_way_in_and_nothing_running(press, attacker, other, cloud, shell):
    service.terminal(other.round, other)
    others = service.start_tool(other.round, other, "nmap", []).run
    press("terminal/", method="get")
    run = press("tools/", {"tool": "nmap", "args": []}).json()["run"]
    grant = granted(attacker)

    lifecycle.end_round(attacker.round, "ended_by_operator")

    assert cloud.edge.sets == {"pool": set(), "spent": set()}
    assert [ToolRun.objects.get(pk=one).stopped_by for one in (run, others)] == ["round_end", None]
    assert granted(attacker) is None and granted(other) is not None
    assert f"grep -v -e ' {grant.name}$'" in cloud.box.matching("authorized_keys")[-1].text
    answer = press("terminal/", method="get")
    assert (answer.status_code, answer.json()["ws_url"], answer.json()["ssh"]) == (200, None, None)
    with pytest.raises(errors.Conflict) as refusal:
        shell(attacker.round, "attack")
    assert refusal.value.code == "round_closed"


def test_the_ssh_host_is_the_address_the_player_browsed_without_the_web_port(browser, learner, cloud, settings):
    settings.ALLOWED_HOSTS = ["10.20.0.12"]
    player = rounds.playing(rounds.opened(rounds.problem()), "attack", learner)
    browser.force_authenticate(player.user)

    ssh = browser.get(url(player.round, "terminal/"), headers={"host": "10.20.0.12:8000"}).json()["ssh"]

    assert (ssh["host"], ssh["port"]) == ("10.20.0.12", 2222)
