import pytest

from cr import config as service
from sandbox import jump
from sandbox.runner import RangeUnavailable
from testing.fakerange import SENSOR_MANAGEMENT, WAF_MANAGEMENT
from training.defence import terminal
from training.round import lifecycle as match

BASE = "/api/rounds/{round}/defence/waf/terminal/"
IDS = "/api/rounds/{round}/defence/ids/terminal/"


def test_the_terminal_is_the_waf_shell_keyed_to_the_round_with_a_jump_key_to_the_analyst_account(
        as_defender, board_round, defender, cyber_range):
    answer = as_defender.get(BASE.format(round=board_round.pk))

    body = answer.json()
    assert answer.status_code == 200
    assert body["ws_url"] == f"/vm-terminal/defence/{board_round.pk}/"
    ssh = body["ssh"]
    assert (ssh["host"], ssh["port"], ssh["user"]) == ("jump.range.test", 2222, jump.JUMP_USER)
    assert (ssh["target_host"], ssh["target_user"]) == (WAF_MANAGEMENT, "analyst")
    assert "PRIVATE KEY" in ssh["private_key"] and ssh["expires_at"]
    grant = jump.granted(defender.pk, service.configured().jump)
    assert grant is not None and grant.address == WAF_MANAGEMENT
    [authorized] = [one for one in cyber_range.gateway.sent if "authorized_keys" in one.text]
    assert authorized.stdin == f"{grant.public_key} {grant.name}\n"
    assert "getent passwd analyst" in authorized.text


def test_the_analyst_grant_is_revoked_when_the_round_ends(as_defender, board_round, defender, cyber_range):
    as_defender.get(BASE.format(round=board_round.pk))
    grant = jump.granted(defender.pk, service.configured().jump)

    match.end_round(board_round, "ended_by_operator")

    assert jump.granted(defender.pk, service.configured().jump) is None
    *_, last = [one for one in cyber_range.gateway.sent if "authorized_keys" in one.text]
    assert f"grep -v -e ' {grant.name}$'" in last.text and "cat >>" not in last.text
    assert not last.stdin or grant.public_key not in last.stdin


def test_the_round_end_kills_what_analyst_left_running_on_the_waf(as_defender, board_round, defender, cyber_range):
    as_defender.get(BASE.format(round=board_round.pk))

    match.end_round(board_round, "ended_by_operator")

    sent = cyber_range.gateway.sent
    [ended] = [one for one in sent if "pkill -KILL -u analyst" in one.text]
    assert ended.argv[:3] == ["sudo", "sh", "-c"]
    assert "crontab -r -u analyst" in ended.text and "terminate-user analyst" in ended.text
    dropped = [one for one in sent if "authorized_keys" in one.text][-1]
    assert sent.index(ended) > sent.index(dropped), "the key goes first so no new shell opens"


def test_a_round_whose_defender_never_opened_the_terminal_leaves_the_waf_alone(board_round, defender, cyber_range):
    match.end_round(board_round, "ended_by_operator")

    assert not [one for one in cyber_range.gateway.sent if "pkill" in one.text]


@pytest.mark.parametrize("which", ["waf", "ids"])
def test_after_the_end_the_terminal_read_answers_that_no_terminal_is_granted_without_an_error(
        as_defender, board_round, defender, which):
    board_round.phase = "ended"
    board_round.save(update_fields=["phase"])

    answer = as_defender.get(f"/api/rounds/{board_round.pk}/defence/{which}/terminal/")

    assert answer.status_code == 200
    assert (answer.json()["ws_url"], answer.json()["ssh"]) == (None, None)


def test_the_waf_shell_opens_as_analyst_not_root_on_the_address_the_player_s_grant_names(
        as_defender, board_round, defender):
    as_defender.get(BASE.format(round=board_round.pk))

    shell = match.terminal_shell(board_round.pk, "defence")

    assert (shell.address, shell.account) == (WAF_MANAGEMENT, "analyst")


def test_the_running_platform_answers_the_terminal_script_s_lookup_with_the_same_line(as_defender, board_round,
                                                                                      defender, client):
    as_defender.get(BASE.format(round=board_round.pk))

    answer = client.get(f"/terminal-shell/defence/{board_round.pk}/")

    assert answer.status_code == 200 and answer.content.decode().split() == [WAF_MANAGEMENT, WAF_MANAGEMENT, "analyst"]


def test_the_running_platform_refuses_the_lookup_of_a_player_without_a_grant(board_round, defender, client):
    answer = client.get(f"/terminal-shell/defence/{board_round.pk}/")

    assert answer.status_code == 403 and answer.content.decode() == "not_a_player"


def test_the_running_platform_refuses_the_lookup_once_the_round_ended_and_the_grant_went(as_defender, board_round,
                                                                                         defender, client):
    as_defender.get(BASE.format(round=board_round.pk))
    match.end_round(board_round, "ended_by_operator")

    answer = client.get(f"/terminal-shell/defence/{board_round.pk}/")

    assert answer.status_code == 403 and answer.content.decode() == "round_closed"


def test_the_ids_terminal_is_a_second_grant_to_analyst_on_the_sensor_s_host_beside_the_waf_one(
        as_defender, board_round, defender, cyber_range):
    as_defender.get(BASE.format(round=board_round.pk))

    answer = as_defender.get(IDS.format(round=board_round.pk))

    body = answer.json()
    assert answer.status_code == 200 and body["ws_url"] == f"/vm-terminal/ids/{board_round.pk}/"
    assert (body["ssh"]["target_host"], body["ssh"]["target_user"]) == (SENSOR_MANAGEMENT, "analyst")
    waf, ids = jump.granted(defender.pk, service.configured().jump), jump.granted(defender.pk, service.configured().jump, "ids")
    assert (waf.address, ids.address) == (WAF_MANAGEMENT, SENSOR_MANAGEMENT)
    [authorized] = [one for one in cyber_range.nodes["sensor"].sent if "authorized_keys" in one.text]
    assert authorized.stdin == f"{ids.public_key} {ids.name}\n" and "getent passwd analyst" in authorized.text
    assert (match.terminal_shell(board_round.pk, "ids").address, match.terminal_shell(board_round.pk, "defence").address) == (
        SENSOR_MANAGEMENT, WAF_MANAGEMENT)


def test_the_round_end_takes_back_the_ids_grant_and_ends_analyst_on_the_sensor_s_host(
        as_defender, board_round, defender, cyber_range):
    as_defender.get(IDS.format(round=board_round.pk))

    match.end_round(board_round, "ended_by_operator")

    assert jump.granted(defender.pk, service.configured().jump, "ids") is None
    sent = cyber_range.nodes["sensor"].sent
    assert [one for one in sent if "pkill -KILL -u analyst" in one.text]
    assert not [one for one in cyber_range.gateway.sent if "pkill" in one.text], "the WAF terminal was never opened"


def waf_drop_fails(monkeypatch, cyber_range) -> None:
    dropped = jump.drop_key

    def drop_key(box, name, account):
        if box is cyber_range.gateway:
            raise RangeUnavailable("cr-waf never reported the command finishing")
        dropped(box, name, account)

    monkeypatch.setattr(jump, "drop_key", drop_key)


def test_a_waf_that_cannot_drop_the_key_still_leaves_the_ids_grant_revoked_and_analyst_ended_on_the_sensor(
        as_defender, board_round, defender, cyber_range, monkeypatch):
    as_defender.get(BASE.format(round=board_round.pk))
    as_defender.get(IDS.format(round=board_round.pk))
    waf_drop_fails(monkeypatch, cyber_range)

    match.end_round(board_round, "ended_by_operator")

    jumps = service.configured().jump
    assert (jump.granted(defender.pk, jumps), jump.granted(defender.pk, jumps, "ids")) == (None, None)
    sensor = cyber_range.nodes["sensor"].sent
    dropped = [one for one in sensor if "authorized_keys" in one.text and "cat >>" not in one.text]
    [ended] = [one for one in sensor if "pkill -KILL -u analyst" in one.text]
    assert dropped and sensor.index(ended) > sensor.index(dropped[-1])
    assert [one for one in cyber_range.gateway.sent if "pkill -KILL -u analyst" in one.text]


def test_a_failed_close_on_either_box_is_still_reported_after_both_were_tried(
        as_defender, board_round, defender, cyber_range, monkeypatch):
    as_defender.get(BASE.format(round=board_round.pk))
    as_defender.get(IDS.format(round=board_round.pk))
    waf_drop_fails(monkeypatch, cyber_range)

    with pytest.raises(RangeUnavailable, match="cr-waf never reported"):
        terminal.revoke_terminal(board_round)

    assert [one for one in cyber_range.nodes["sensor"].sent if "pkill -KILL -u analyst" in one.text]
