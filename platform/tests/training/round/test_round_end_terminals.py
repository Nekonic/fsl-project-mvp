import pytest

from tests.training.round.conftest import pvp
from training.round import lifecycle as service


@pytest.mark.parametrize("started", [True, False])
def test_a_round_s_end_closes_its_web_terminals_once_their_grants_are_revoked(monkeypatch, allocation, learner, other,
                                                                             started):
    happened = []
    monkeypatch.setattr("training.attack.actions.revoke_terminal", lambda found: happened.append("attack revoked"))
    monkeypatch.setattr("training.defence.terminal.revoke_terminal", lambda found: happened.append("defence revoked"))
    monkeypatch.setattr("sandbox.terminals.close", lambda round_id: happened.append(f"round {round_id} closed"))
    found = pvp(allocation, learner, other)
    if started:
        found = service.start_round(found)

    service.end_round(found, "ended_by_operator")

    closed = f"round {found.pk} closed"
    assert closed in happened
    assert happened.index(closed) > max(happened.index("attack revoked"), happened.index("defence revoked"))
