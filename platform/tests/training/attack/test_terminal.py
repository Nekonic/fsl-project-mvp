import pytest

from cr import errors
from sandbox import jump
from testing.fakerange import KALI_MANAGEMENT
from tests.training.attack.conftest import codes, url
from training.attack import actions as service
from training.round import lifecycle as match

pytestmark = pytest.mark.django_db


def test_the_terminal_grant_names_a_player_ttyd_path_and_a_jump_key_to_kali(as_attacker, attacker, cloud):
    answer = as_attacker.get(url(attacker.round, "terminal/"))

    body = answer.json()
    assert answer.status_code == 200
    assert body["ws_url"] == f"/vm-terminal/attack/{attacker.round_id}/"
    ssh = body["ssh"]
    assert (ssh["host"], ssh["port"], ssh["user"]) == ("jump.range.test", 2222, "jump")
    assert (ssh["target_host"], ssh["target_user"]) == (KALI_MANAGEMENT, "kali")
    assert "PRIVATE KEY" in ssh["private_key"] and ssh["expires_at"]
    grant = jump.granted(attacker.pk, service.configured().jump)
    assert grant is not None and grant.address == KALI_MANAGEMENT
    [authorized] = cloud.box.matching("authorized_keys")
    assert authorized.stdin == f"{grant.public_key} {grant.name}\n"


def test_the_grant_is_revoked_when_the_round_closes(as_attacker, attacker, cloud):
    as_attacker.get(url(attacker.round, "terminal/"))
    grant = jump.granted(attacker.pk, service.configured().jump)

    service.close(attacker.round)

    assert jump.granted(attacker.pk, service.configured().jump) is None
    added, dropped = cloud.box.matching("authorized_keys")
    assert f"grep -v -e ' {grant.name}$'" in dropped.text and "cat >>" not in dropped.text
    assert not dropped.stdin or grant.public_key not in dropped.stdin


def test_after_the_end_the_terminal_read_answers_that_no_terminal_is_granted_without_an_error(as_attacker, attacker):
    attacker.round.phase = "ended"
    attacker.round.save(update_fields=["phase"])

    answer = as_attacker.get(url(attacker.round, "terminal/"))

    assert answer.status_code == 200
    assert (answer.json()["ws_url"], answer.json()["ssh"]) == (None, None)
    assert jump.granted(attacker.pk, service.configured().jump) is None


def test_the_kali_shell_opens_as_the_learner_account_on_the_address_the_player_s_grant_names(
        as_attacker, attacker, cloud, monkeypatch):
    monkeypatch.setattr(match, "range_of", lambda found: cloud)
    as_attacker.get(url(attacker.round, "terminal/"))

    shell = match.terminal_shell(attacker.round_id, "attack")

    assert (shell.address, shell.alias, shell.account) == (KALI_MANAGEMENT, KALI_MANAGEMENT, "kali")


def test_no_kali_shell_opens_for_a_player_that_was_never_granted_one(attacker, cloud, monkeypatch):
    monkeypatch.setattr(match, "range_of", lambda found: cloud)

    with pytest.raises(errors.NotAPlayer):
        match.terminal_shell(attacker.round_id, "attack")


def test_no_kali_shell_opens_once_the_round_ended(as_attacker, attacker, cloud, monkeypatch):
    monkeypatch.setattr(match, "range_of", lambda found: cloud)
    as_attacker.get(url(attacker.round, "terminal/"))
    attacker.round.phase = "ended"
    attacker.round.save(update_fields=["phase"])

    with pytest.raises(errors.Conflict) as refused:
        match.terminal_shell(attacker.round_id, "attack")
    assert refused.value.code == "round_closed"


def test_an_attack_player_opens_no_shell_on_the_defence_side(as_attacker, attacker, cloud, monkeypatch):
    monkeypatch.setattr(match, "range_of", lambda found: cloud)
    as_attacker.get(url(attacker.round, "terminal/"))

    with pytest.raises(errors.NotAPlayer):
        match.terminal_shell(attacker.round_id, "defence")


def test_opening_the_attack_terminal_logs_how_long_each_step_took(as_attacker, attacker, cloud, caplog):
    caplog.set_level("INFO", logger="training.attack.actions")

    as_attacker.get(url(attacker.round, "terminal/"))

    said = [record.getMessage() for record in caplog.records if record.name == "training.attack.actions"]
    assert [line.split(": ", 1)[1].rsplit(" took ", 1)[0] for line in said][-2:] == [
        "attack terminal: reaching kali", "attack terminal: granting the jump key"], (
        "review r25 A8: round 959's 90 s wait could not be traced")
