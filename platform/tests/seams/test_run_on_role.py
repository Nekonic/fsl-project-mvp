import json
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from sandbox import substrate
from testing.fakes import FakeRunner
from tests import rounds
from training.models import Allocation


@pytest.mark.django_db
def test_a_command_for_an_allocation_runs_on_the_slot_it_holds_and_on_none_once_it_is_closed(monkeypatch):
    closed, held = (Allocation.objects.create(
        wargame_id=rounds.problem().wargame_id, purpose="round", slot=slot, browse_marker=f"m{slot}",
        expires_at=timezone.now() + timedelta(hours=1), closed=given) for slot, given in ((1, timezone.now()), (2, None)))
    asked = []

    class Range:
        def runner(self, role):
            asked.append(role)
            return FakeRunner().answer("id", "uid=0", 3)

    monkeypatch.setattr(substrate, "slot_range", lambda slot: asked.append(slot) or Range())
    said = StringIO()

    call_command("run_on_role", "kali", json.dumps(["id"]), "--allocation", str(held.pk), stdout=said)

    assert asked == [2, "kali"]
    assert said.getvalue() == 'cr.platform.answer={"exit_code": 3, "output": "uid=0"}\n'
    with pytest.raises(CommandError, match="is closed, so it holds no slot"):
        call_command("run_on_role", "kali", json.dumps(["id"]), "--allocation", str(closed.pk), stdout=said)
    assert asked == [2, "kali"], "the slot may be another learner's by now"
