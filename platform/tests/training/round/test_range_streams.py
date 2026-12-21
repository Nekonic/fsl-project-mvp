import json

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from telemetry import stream
from tests.shape import refused
from training.content import checks, trials
from training.content import wargames as stored
from training.models import Allocation, WargameVersion
from training.round import allocation as allocations
from training.round import deadlines
from training.round import watch
from tests.training.round.conftest import keep_ready

STREAM = "text/event-stream"


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(stream, "KEEP_ALIVE_SECONDS", 0.05)


def fields(chunk: str) -> dict:
    held: dict = {}
    for line in chunk.strip("\n").split("\n"):
        name, _, value = line.partition(": ")
        held[name or "comment"] = value
    return held


def opened(client, path: str):
    answer = client.get(path, HTTP_ACCEPT=STREAM)
    return answer, (chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in answer.streaming_content)


def next_state(chunks) -> dict:
    for chunk in chunks:
        said = fields(chunk)
        if said.get("event") == "state":
            return json.loads(said["data"])
    raise AssertionError("the stream ended before a state")


def test_the_allocation_stream_opens_on_its_state_and_sends_it_again_once_its_slot_s_build_moves(as_learner, cloud,
                                                                                              quick):
    keep_ready({})
    cloud.standing_from_the_start = False
    shown = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json").json()

    answer, chunks = opened(as_learner, f"/api/allocations/{shown['allocation']}/stream/")
    opening = fields(next(chunks))
    deadlines.advance_slot_build(shown["slot"])
    later = next_state(chunks)

    assert answer.status_code == 200 and answer["Content-Type"].startswith(STREAM)
    assert answer["Cache-Control"] == "no-cache" and answer["X-Accel-Buffering"] == "no"
    assert opening["event"] == "state" and opening["retry"] == "3000"
    assert json.loads(opening["data"]) == {"ready": False, "closed": False, "settled": False}
    assert later == {"ready": True, "closed": False, "settled": False}


def test_a_quiet_allocation_stream_sends_a_keep_alive_comment(as_learner, allocation, quick):
    answer, chunks = opened(as_learner, f"/api/allocations/{allocation.pk}/stream/")
    next(chunks)

    assert next(chunks) == stream.KEEP_ALIVE


def test_the_allocation_stream_says_settled_once_its_allocation_closes_and_then_ends(as_learner, allocation, learner,
                                                                                    quick):
    answer, chunks = opened(as_learner, f"/api/allocations/{allocation.pk}/stream/")
    next(chunks)

    allocations.close_allocation(allocation, by=learner)
    left = [fields(chunk) for chunk in chunks]

    states = [json.loads(said["data"]) for said in left if said.get("event") == "state"]
    assert states[-1] == {"ready": False, "closed": True, "settled": True}


def test_a_learner_who_does_not_operate_the_allocation_is_refused_its_stream(browser, allocation, other):
    browser.force_authenticate(other)

    refused(browser.get(f"/api/allocations/{allocation.pk}/stream/", HTTP_ACCEPT=STREAM), 403, "not_operator")


def test_a_stored_check_line_tells_its_allocation_and_a_closed_check_allocation_settles_once_its_check_ends(
        staff, cloud):
    keep_ready({})
    version = stored.latest(stored.stored_wargame("w1"))
    held = allocations.open_check(staff, "w1", version.number, lambda wargame: None, checks.CLOSE_GRACE)
    WargameVersion.objects.filter(pk=version.pk).update(check_result={
        "state": checks.RUNNING, "allocation": held.pk, "started": timezone.now().isoformat(), "finished": None,
        "lines": []})
    seen = deadlines.allocation_seen(held)
    lines = checks.Lines(version.pk, held.pk)

    lines.add(checks.RANGE_READY, True)
    told = deadlines.allocation_seen(held)
    Allocation.objects.filter(pk=held.pk).update(closed=timezone.now())
    held.refresh_from_db()
    while_running = watch.allocation_settled(held)
    lines.finish()

    assert told != seen
    assert while_running is False and watch.allocation_settled(held) is True
    assert deadlines.allocation_seen(held) != told


def test_the_staff_range_stream_sends_a_state_again_when_an_allocation_opens_or_any_slot_changes(as_staff, cloud,
                                                                                                learner, quick):
    answer, chunks = opened(as_staff, "/api/staff/range/stream/")
    opening = fields(next(chunks))

    allocations.open_allocation(learner, "w1")
    after_open = next_state(chunks)
    deadlines.slot_changed(4)
    after_slot = next_state(chunks)

    assert answer.status_code == 200 and opening["event"] == "state" and opening["retry"] == "3000"
    assert after_open == after_slot == {"settled": False}


def test_a_learner_is_refused_the_staff_range_stream(db, learner):
    client = APIClient(REMOTE_ADDR="10.0.0.5")
    client.force_authenticate(learner)

    refused(client.get("/api/staff/range/stream/", HTTP_ACCEPT=STREAM), 403, "not_staff")


def test_a_saved_wargame_version_tells_the_stream_of_its_open_try_range(staff, cloud):
    keep_ready({})
    shown, _ = trials.open_range("w1", staff)
    held = Allocation.objects.get(pk=shown["allocation"])
    seen = deadlines.allocation_seen(held)

    trials.version_saved("w1")
    trials.version_saved("w2")

    assert deadlines.allocation_seen(held)[0] == seen[0] + 1
