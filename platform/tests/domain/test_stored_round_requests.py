import gzip
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from domain.scoring.correlate import correlate
from domain.scoring.metrics import free_actions, request_cells, sent_to
from domain.types import ActionRecord, DetectionRecord, SentRequest

STORED = Path(__file__).resolve().parents[1] / "fixtures" / "rounds-1078-1079.json.gz"


def stored(round_id):
    return json.loads(gzip.decompress(STORED.read_bytes()))[round_id]


def moment(text):
    return datetime.fromisoformat(text) if text else None


def detections_of(held):
    uris, rules = held["uris"], held["rules"]
    return [DetectionRecord(detection_id=one[0], timestamp=moment(one[1]), src_ip=one[2], marker=one[3], engine=one[4],
                            rule=rules[one[5]][0], signature=rules[one[5]][1], uri=uris[one[6]] or None,
                            blocked=bool(one[7]))
            for one in held["detections"]]


def marked_of(held, marker):
    sent = []
    for one in held["marked"].get(marker or "", ()):
        logged = moment(one[7]) or moment(one[1])
        sent.append(SentRequest(key=one[0], ip=one[2], started=logged - timedelta(seconds=one[5]), ended=logged,
                                path=held["uris"][one[4]], marker=marker))
    return tuple(sent)


def actions_of(held):
    uris = held["uris"]
    made = []
    for one in held["actions"]:
        sent = marked_of(held, one[2])
        made.append(ActionRecord(action_id=one[0], kind=one[1], marker=one[2], correlation=one[3], source_ip=one[4],
                                 started_at=moment(one[5]), ended_at=moment(one[6]), case_id=one[7], malicious=one[8],
                                 method=one[9], path=uris[one[10]] or None, status=one[11],
                                 requests=len(sent) if sent else one[12], logged_at=moment(one[13]), took=one[14],
                                 sent=sent))
    return made


def test_round_1079_s_sqlmap_run_drew_alerts_on_no_more_requests_than_it_sent():
    held = stored("1079")
    seen = detections_of(held)
    [(marker, _)] = held["marked"].items()
    sent = marked_of(held, marker)

    owners = sent_to(sent, seen)
    cells = request_cells([one.key for one in sent], owners, seen)

    assert (cells.count, cells.alerted_requests) == (2187, 2187), (
        "review r55 N1: round 1079's row read 2,188 alerted of 2,187 requests; a SLEEP(5) request's IDS alert, "
        "stamped when the answer came back 5 s after the WAF logged it, was paired with no WAF record and counted "
        "as one more request")
    assert set(owners) == {one.detection_id for one in seen}


def test_a_slow_request_s_ids_alert_belongs_to_that_request_not_the_retry_that_started_as_it_ended():
    held = stored("1079")
    seen = detections_of(held)
    [(marker, _)] = held["marked"].items()
    sent = marked_of(held, marker)
    slow = sorted((one for one in sent if "SLEEP%285%29%29%29hiFE" in (one.path or "")), key=lambda one: one.started)

    owners = sent_to(sent, seen)

    ids_owners = [owners[one.detection_id] for one in sorted(seen, key=lambda one: one.timestamp)
                  if one.engine == "ids" and one.uri == slow[0].path]
    assert ids_owners == [one.key for one in slow]


@pytest.mark.parametrize("round_id", ["1078", "1079"])
def test_no_origin_of_a_stored_round_has_more_alerted_requests_than_requests(round_id):
    held = stored(round_id)
    seen = detections_of(held)
    cases = [action.as_case() for action in actions_of(held)]

    rows = free_actions(correlate(cases, seen), cases, seen)

    assert rows and all(row.alerted_requests <= row.requests for row in rows), [
        (row.ip, row.requests, row.alerted_requests) for row in rows]
