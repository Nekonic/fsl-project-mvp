import pytest

from cr.config import configured
from sandbox import jump
from sandbox.runner import RangeUnavailable
from testing.fakerange import SENSOR_MANAGEMENT, WAF_MANAGEMENT
from tests.shape import refused
from tests.training.defence.conftest import url
from training.defence import terminal
from training.models import Player
from training.round import lifecycle

BOXES = {"waf": ("defence", WAF_MANAGEMENT, ""), "ids": ("ids", SENSOR_MANAGEMENT, "ids")}


def sent(cyber_range, which, part):
    box = cyber_range.gateway if which == "waf" else cyber_range.node_runner("sensor")
    return [at for at, one in enumerate(box.sent) if part in one.text]


@pytest.mark.parametrize("opened", ["waf", "ids"])
def test_each_terminal_is_a_shell_and_a_key_as_analyst_on_its_own_box_until_the_round_ends(
        as_defender, w1_round, defender, cyber_range, es, client, opened):
    other = Player.objects.exclude(pk=defender.pk).first()
    jump.open_access(other.pk, WAF_MANAGEMENT, cyber_range.gateway, "analyst", configured().jump)
    shell, address, which = BOXES[opened]
    lookup = f"/terminal-shell/{shell}/{w1_round.pk}/"
    assert client.get(lookup).content == b"not_a_player"

    shown = as_defender.get(url(w1_round, f"{opened}/terminal/")).json()

    grant = jump.granted(defender.pk, configured().jump, which)
    box = cyber_range.gateway if opened == "waf" else cyber_range.node_runner("sensor")
    assert shown["ws_url"] == f"/vm-terminal/{shell}/{w1_round.pk}/"
    assert {key: shown["ssh"][key] for key in ("host", "port", "user", "target_host", "target_user")} == {
        "host": "jump.range.test", "port": 2222, "user": jump.JUMP_USER, "target_host": address,
        "target_user": "analyst"}
    assert "PRIVATE KEY" in shown["ssh"]["private_key"] and shown["ssh"]["expires_at"]
    assert box.sent[sent(cyber_range, opened, "authorized_keys")[-1]].stdin == f"{grant.public_key} {grant.name}\n"
    assert client.get(lookup).content.decode().split() == [address, address, "analyst"]

    lifecycle.end_round(w1_round, "ended_by_operator")

    assert jump.granted(defender.pk, configured().jump, which) is None
    assert jump.granted(other.pk, configured().jump) is not None
    [ended], dropped = sent(cyber_range, opened, "pkill -KILL -u analyst"), sent(cyber_range, opened, grant.name)[-1]
    assert dropped < ended, "the key goes first so no new shell opens"
    assert sent(cyber_range, "ids" if opened == "waf" else "waf", "pkill") == []
    assert client.get(lookup).content == b"round_closed"


def test_a_terminal_opens_only_while_the_round_runs(as_defender, w1_round):
    w1_round.phase = "created"
    w1_round.save(update_fields=["phase"])
    for which in BOXES:
        refused(as_defender.get(url(w1_round, f"{which}/terminal/")), 409, "round_not_started")

    w1_round.phase = "ended"
    w1_round.save(update_fields=["phase"])
    for which in BOXES:
        assert as_defender.get(url(w1_round, f"{which}/terminal/")).json() == {"ws_url": None, "ssh": None}


def test_a_waf_that_cannot_drop_its_key_is_reported_after_both_terminals_were_closed(
        as_defender, w1_round, defender, cyber_range, monkeypatch):
    for which in BOXES:
        as_defender.get(url(w1_round, f"{which}/terminal/"))
    dropped = jump.drop_key

    def drop_key(box, name, account):
        if box is cyber_range.gateway:
            raise RangeUnavailable("cr-waf never reported the command finishing")
        dropped(box, name, account)

    monkeypatch.setattr(jump, "drop_key", drop_key)

    with pytest.raises(RangeUnavailable, match="cr-waf never reported"):
        terminal.revoke_terminal(w1_round)

    assert [jump.granted(defender.pk, configured().jump, which) for which in ("", "ids")] == [None, None]
    assert [len(sent(cyber_range, which, "pkill -KILL -u analyst")) for which in BOXES] == [1, 1]
