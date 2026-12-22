from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.correlate import correlate
from domain.types import CaseRecord, DetectionRecord

T0 = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)
HERE, ELSEWHERE = "5.188.10.10", "181.8.0.10"


def marked(marker, source_ip=HERE):
    return CaseRecord(marker, marker, True, "marker", marker, source_ip, T0, T0 + timedelta(seconds=5))


def window(marker, source_ip=HERE, path=None):
    return CaseRecord(marker, marker, None, "window", marker, source_ip, T0, T0 + timedelta(seconds=5), path=path)


def alert(detection_id, at=3.0, marker=None, src_ip=HERE, uri=""):
    return DetectionRecord(detection_id, T0 + timedelta(seconds=at), src_ip, marker, uri=uri)


@pytest.mark.parametrize("requests, alerts, belongs", [
    pytest.param([marked("a"), marked("b")], [alert("1", marker="b"), alert("2", marker="a"), alert("3", marker="b")],
                 [["2"], ["1", "3"]], id="a marked request takes every alert on its marker"),
    pytest.param([marked("a")], [alert("1", marker="a", at=9999), alert("2", at=3)], [["1"]],
                 id="a marked request reads the marker and never the time"),
    pytest.param([marked("a")], [alert("1", marker="a", src_ip=ELSEWHERE), alert("2", marker="a", src_ip=None)], [["2"]],
                 id="a marker copied by another address is not the request's"),
    pytest.param([marked("a", source_ip=None)], [alert("1", marker="a", src_ip=ELSEWHERE)], [["1"]],
                 id="a request with no known address takes its marker from any"),
    pytest.param([window("a")], [alert("last", at=7), alert("late", at=7.001), alert("early", at=-2.001), alert("first", at=-2)],
                 [["last", "first"]], id="a window takes two seconds on either side, in the order the alerts came"),
    pytest.param([window("a"), window("none", source_ip=None)], [alert("1", src_ip=ELSEWHERE), alert("2", src_ip=None)],
                 [[], []], id="a window takes alerts of its own address only"),
    pytest.param([window("a"), marked("b")], [alert("1", marker="b"), alert("2", marker="a")], [["2"], ["1"]],
                 id="a window leaves an alert to the marked request of the same address"),
    pytest.param([window("a", source_ip=ELSEWHERE), marked("b")], [alert("1", marker="b", src_ip=ELSEWHERE)], [["1"], []],
                 id="a window keeps an alert that copies the marker of another address's request"),
    pytest.param([window("a"), marked("b", source_ip=None)], [alert("1", marker="b")], [[], ["1"]],
                 id="a window leaves an alert to a marked request with no known address"),
    pytest.param([window("a"), marked("b")], [alert("1", marker="never-sent")], [["1"], []],
                 id="a window keeps an alert whose marker no request sent"),
    pytest.param([window("a", path="/a"), window("b", path="/b"), window("any")],
                 [alert("on b", uri="/b"), alert("on none"), alert("too late", uri="/b", at=8)],
                 [["on none"], ["on b", "on none"], ["on b", "on none"]],
                 id="a request with a path takes the alerts on that path and those on none"),
])
def test_an_alert_belongs_to_the_request_that_drew_it(requests, alerts, belongs):
    matches = correlate(requests, alerts).matches

    assert [list(match.detection_ids) for match in matches] == belongs
    assert [match.detected for match in matches] == [bool(found) for found in belongs]
