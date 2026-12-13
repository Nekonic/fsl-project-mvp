from __future__ import annotations

from training.defence import rules as defence
from training.models import Round
from training.round import deadlines, lifecycle

REPLAY = "replay"

replays = deadlines.Coalesced("reload")


def waf_reloaded(found: Round) -> None:
    made = defence.record_waf_reload(found)
    spent = lifecycle.spent_by_versions(found)
    if made is not None or spent:
        lifecycle.apart(found, "ending it if the reload ended it", lifecycle.end_if_due)
    if defence.untested(found):
        queue_replay(found)


def queue_replay(found: Round) -> None:
    round_id = found.pk
    replays.run((round_id, REPLAY), lambda: replayed(round_id))


def replayed(round_id: int) -> None:
    found = Round.objects.select_related("allocation").filter(pk=round_id).first()
    if found is None:
        return
    defence.replay_waf_versions(found, waiting=True)
    lifecycle.apart(found, "ending it if the replay ended it", lifecycle.end_if_due)
