from datetime import datetime, timedelta, timezone

from domain.scoring.correlate import correlate
from domain.scoring.metrics import free_actions, per_case
from domain.types import CaseMatch, CaseRecord, CorrelationResult, DetectionRecord

T0 = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)


def result(*matches, warnings=()):
    return CorrelationResult(matches=tuple(matches), unmatched_detection_ids=(), warnings=tuple(warnings))


def match(case_id, malicious, detected):
    return CaseMatch(case_id=case_id, name=case_id, malicious=malicious,
                     detection_ids=("d",) if detected else (), detected=detected)


def case(case_id, malicious, correlation="marker", source_ip=None, expect=None, marker=None):
    return CaseRecord(case_id=case_id, name=case_id, malicious=malicious, correlation=correlation,
                      marker=marker or case_id, source_ip=source_ip, started_at=T0,
                      ended_at=T0 + timedelta(seconds=5), expect=expect)


def det(detection_id, marker=None, src_ip=None, signature="", blocked=False):
    return DetectionRecord(detection_id=detection_id, timestamp=T0 + timedelta(seconds=1), src_ip=src_ip,
                           marker=marker, signature=signature, blocked=blocked)


def test_per_case_holds_only_declared_cases_with_their_alerts_and_corroboration():
    cases = [case("sqli", True, expect="SQL"), case("browse", False), case("free", None, "window", "10.0.0.5")]
    alerts = [det("d1", marker="sqli", signature="SQL Injection Attack"), det("d2", src_ip="10.0.0.5")]

    rows = per_case(correlate(cases, alerts), cases, alerts)

    assert [(r.case_id, r.detected, r.corroborated, r.alerts) for r in rows] == [
        ("sqli", True, True, 1), ("browse", False, None, 0)]


def test_a_signature_that_also_fires_on_benign_traffic_corroborates_nothing():
    catch_all = "SQL XSS traversal"
    cases = [case("sqli", True, expect="SQL"), case("browse", False)]
    alerts = [det("d1", marker="sqli", signature=catch_all), det("d2", marker="browse", signature=catch_all)]

    rows = per_case(correlate(cases, alerts), cases, alerts)

    assert rows[0].corroborated is False
    assert rows[1].detected


def test_free_actions_are_reported_by_origin():
    cases = [case("a1", None, "window", "10.0.0.5"), case("a2", None, "window", "10.0.0.5"),
             case("a3", None, "window", "10.0.0.6"), case("sqli", True)]
    alerts = [det("d1", src_ip="10.0.0.5", blocked=True), det("d2", src_ip="10.0.0.5"), det("d3", marker="sqli")]

    rows = free_actions(correlate(cases, alerts), cases, alerts)

    assert [(r.ip, r.actions, r.alerts, r.refused) for r in rows] == [("10.0.0.5", 2, 2, 1), ("10.0.0.6", 1, 0, 0)]

