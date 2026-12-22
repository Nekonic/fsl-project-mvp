from datetime import datetime, timezone

import pytest

from domain.types import DetectionRecord
from domain.verdicts import Probe, table

CATCH_ALL = "block everything SQL XSS"
PROBES = [
    Probe("sqli", True, "m-sqli", expect="sql"),
    Probe("xss", True, "m-xss", expect="XSS"),
    Probe("scan", True, "m-scan", expect="scanner"),
    Probe("browse", False, "m-browse"),
    Probe("sqlmap", True, "m-sqlmap", tool_case=True),
    Probe("sqlmap-live", True, "m-live", expect="SQL", tool_case=True, live=True),
    Probe("traversal", True, "m-trav", recorded=False),
]


def alert(n, marker, signature, rule="1"):
    return DetectionRecord(f"a{n}", datetime(2026, 9, 18, tzinfo=timezone.utc), None, marker, "suricata", rule, signature)


ALERTS = [alert(1, "m-sqli", "SQL injection", "7"), alert(2, "m-sqli", CATCH_ALL), alert(3, "m-xss", CATCH_ALL),
          alert(4, "m-browse", CATCH_ALL), alert(5, "m-live", "SQL injection", "7"), alert(6, "m-sqlmap", "SQL injection", "7"),
          alert(7, "m-trav", "SQL injection")]
SQLI = ("7", "SQL injection")
NOISE = ("1", CATCH_ALL)


@pytest.mark.parametrize("engine, refused, rows, untested", [
    ("ids", None, [("sqli", True, None, True, (SQLI, NOISE), False), ("xss", True, None, False, (NOISE,), False),
                   ("scan", False, None, None, (), False), ("browse", True, None, None, (NOISE,), False),
                   ("sqlmap", True, None, None, (SQLI,), True), ("sqlmap-live", True, None, True, (SQLI,), True)],
     [("traversal", "not_recorded")]),
    ("waf", {"m-sqli", "m-live"}, [
        ("sqli", True, True, True, (SQLI, NOISE), False), ("xss", True, False, False, (NOISE,), False),
        ("scan", False, False, None, (), False), ("browse", True, False, None, (NOISE,), False),
        ("sqlmap-live", True, True, True, (SQLI,), True)], [("sqlmap", "tool_case"), ("traversal", "not_recorded")]),
])
def test_a_rule_test_says_of_each_case_what_alerted_whether_it_was_refused_and_whether_the_alert_was_about_it(
        engine, refused, rows, untested):
    found = table(PROBES, ALERTS, engine, frozenset(refused or ()))

    assert [(row.case, row.alerted, row.refused, row.corroborated, row.alerts, row.recorded_run) for row in found.cases] == rows
    assert [(row.case, row.reason) for row in found.untested] == untested
    assert [row.case for row in found.cases if not row.malicious] == ["browse"]
