from datetime import datetime, timedelta, timezone

from domain.scoring.objectives import Attempt, breaches
from domain.types import RESPONSE_ORIGIN, RESPONSE_VERSION, ObjectiveRecord, ResponseRecord

T0 = datetime(2026, 12, 11, 9, 0, 0, tzinfo=timezone.utc)
ATTACKER = "5.188.10.10"


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def action(marker, start, case_id="request", malicious=None, alerted=False, source_ip=ATTACKER, lasted=1.0):
    return Attempt(case_id=case_id, marker=marker, started_at=at(start), ended_at=at(start + lasted),
                   malicious=malicious, detected=alerted, detection_ids=(f"alert-{marker}",) if alerted else (),
                   source_ip=source_ip, first_alert_at=at(start) if alerted else None)


def version(seconds, number, replayed=(), refused=(), denies=()):
    return ResponseRecord(at(seconds), RESPONSE_VERSION, replayed=frozenset(replayed), refused=frozenset(refused),
                          version=number, denies=frozenset(denies))


def deny(seconds, source_ip=ATTACKER):
    return ResponseRecord(at(seconds), RESPONSE_ORIGIN, source_ip, by="deny")


def test_a_defender_failed_penalty_loss_is_neither_detected_nor_answered_whatever_the_round_held():
    sqli = action("m-sqli", 0, case_id="sqli", malicious=True, alerted=True)
    penalty = ObjectiveRecord("db", "db", achieved_at=at(30), penalty=True, cases=("sqli",))

    [lost] = breaches([penalty], [sqli], [deny(10), version(12, 2, {"m-sqli"}, {"m-sqli"})])

    assert lost.penalty
    assert (lost.detected, lost.responded, lost.response_seconds, lost.response) == (False, False, None, None), (
        "CLAUDE.md: the third mistake records every objective not yet lost as lost without a response, marked "
        "penalty; it is the platform's rule, not the attacker's achievement")
    assert (lost.window_actions, lost.window_origins, lost.attributed_marker, lost.detection_ids,
            lost.missed, lost.first_action_at) == (0, (), None, (), (), None)
