import json
from itertools import islice

import pytest
from django.utils import timezone

from telemetry import stream
from tests.shape import refused
from tests.training.round.conftest import keep_ready
from training.content import checks, trials
from training.content import wargames as stored
from training.models import Allocation, WargameVersion
from training.round import allocation as allocations
from training.round import deadlines, lifecycle, watch

STREAM, CHUNKS_READ = "text/event-stream", 40


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(stream, "KEEP_ALIVE_SECONDS", 0.05)


def fields(chunk: str) -> dict:
    held: dict = {}
    for line in chunk.strip("\n").split("\n"):
        name, _, value = line.partition(": ")
        held[name or "comment"] = value
    return held


def opened(client, path: str, **given):
    answer = client.get(path, HTTP_ACCEPT=STREAM, **given)
    return answer, (chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in answer.streaming_content)


def next_state(chunks) -> dict:
    for chunk in islice(chunks, CHUNKS_READ):
        said = fields(chunk)
        if said.get("event") == "state":
            return json.loads(said["data"])
    raise AssertionError("the stream ended before a state")


def test_an_allocation_s_stream_says_each_state_its_range_reaches_and_ends_once_it_is_closed(as_learner, cloud, learner,
                                                                                            other):
    keep_ready({})
    cloud.standing_from_the_start = False
    allocations.open_allocation(other, "w1")
    held = allocations.open_allocation(learner, "w2")

    answer, chunks = opened(as_learner, f"/api/allocations/{held.pk}/stream/")
    first = fields(next(chunks))
    quiet = next(chunks)
    deadlines.advance_slot_build(held.slot)
    built = next_state(chunks)
    allocations.close_allocation(held, by=learner)
    left = [json.loads(said["data"]) for said in map(fields, islice(chunks, CHUNKS_READ)) if said.get("event") == "state"]
    as_learner.force_authenticate(other)

    assert answer.status_code == 200 and answer["Content-Type"].startswith(STREAM)
    assert (answer["Cache-Control"], answer["X-Accel-Buffering"], first["retry"]) == ("no-cache", "no", "3000")
    assert json.loads(first["data"]) == {"ready": False, "closed": False, "settled": False} and quiet == stream.KEEP_ALIVE
    assert built == {"ready": True, "closed": False, "settled": False}
    assert left[-1] == {"ready": False, "closed": True, "settled": True}
    refused(as_learner.get(f"/api/allocations/{held.pk}/stream/", HTTP_ACCEPT=STREAM), 403, "not_operator")


@pytest.mark.parametrize("path", ["/api/allocations/{}/stream/", "/api/staff/range/stream/", "/api/rounds/stream/"])
def test_a_stream_ends_once_its_reader_has_left(as_staff, cloud, staff, monkeypatch, path):
    monkeypatch.setattr(stream, "LOOK_SECONDS", 0.01)
    left = []

    answer, chunks = opened(as_staff, path.format(allocations.open_allocation(staff, "w1").pk),
                            **{stream.READER_LEFT: lambda: bool(left)})
    first, still = next(chunks), next(chunks)
    left.append(True)

    assert fields(first)["event"] == "state" and still == stream.KEEP_ALIVE
    assert list(islice(chunks, CHUNKS_READ)) == []


def test_a_check_s_range_tells_each_line_and_settles_once_its_check_has_ended(staff, cloud):
    keep_ready({})
    version = stored.latest(stored.stored_wargame("w1"))
    held = allocations.open_check(staff, "w1", version.number, lambda wargame: None, checks.CLOSE_GRACE)
    WargameVersion.objects.filter(pk=version.pk).update(check_result={
        "state": checks.RUNNING, "allocation": held.pk, "started": timezone.now().isoformat(), "finished": None,
        "lines": []})
    lines, seen = checks.Lines(version.pk, held.pk), [deadlines.allocation_seen(held)]

    lines.add(checks.RANGE_READY, True)
    seen.append(deadlines.allocation_seen(held))
    Allocation.objects.filter(pk=held.pk).update(closed=timezone.now())
    held.refresh_from_db()
    while_running = watch.allocation_settled(held)
    lines.finish()
    seen.append(deadlines.allocation_seen(held))

    assert len(set(seen)) == 3 and while_running is False and watch.allocation_settled(held) is True


def test_the_staff_range_stream_says_so_when_a_range_opens_or_any_slot_changes(as_staff, cloud, learner):
    answer, chunks = opened(as_staff, "/api/staff/range/stream/")
    first = fields(next(chunks))

    allocations.open_allocation(learner, "w1")
    after_a_press = next_state(chunks)
    deadlines.slot_changed(4)

    assert answer.status_code == 200 and (first["event"], first["retry"]) == ("state", "3000")
    assert after_a_press == next_state(chunks) == {"settled": False}


def test_a_saved_wargame_version_tells_the_stream_of_its_own_try_range_only(staff, cloud):
    keep_ready({})
    held = Allocation.objects.get(pk=trials.open_range("w1", staff)[0]["allocation"])
    seen = deadlines.allocation_seen(held)[0]

    trials.version_saved("w1")
    trials.version_saved("w2")

    assert deadlines.allocation_seen(held)[0] == seen + 1


def test_a_member_s_round_stream_says_so_when_a_round_of_theirs_or_with_an_open_seat_changes(as_learner, cloud, learner, other,
                                                                                            make_user):
    stranger = make_user("stranger")
    held, elsewhere = (allocations.open_allocation(user, "w1") for user in (other, stranger))
    answer, chunks = opened(as_learner, "/api/rounds/stream/")
    first = fields(next(chunks))
    against = lambda by, seat: {"attack": {"username": by.username}, "defence": seat}

    def told_by(step, *given, **named) -> tuple[bool, object]:
        since = deadlines.rounds_seen(learner.pk)
        done = step(*given, **named)
        return deadlines.rounds_seen(learner.pk) != since, done

    named, made = told_by(lifecycle.create_round, held, None, "pvp", against(other, {"username": learner.username}), other)
    again = next_state(chunks)
    quiet = next(chunks)
    started, _ = told_by(lifecycle.start_round, made.round)
    ended, _ = told_by(lifecycle.end_round, made.round, "ended_by_operator")
    opened_seat, theirs = told_by(lifecycle.create_round, elsewhere, None, "pvp", against(stranger, {"open": True}), stranger)
    taken, _ = told_by(lifecycle.join, theirs.round, "defence", make_user("fourth"))
    not_theirs, _ = told_by(lifecycle.discard_round, theirs.round)

    assert answer.status_code == 200 and (first["event"], first["retry"]) == ("state", "3000")
    assert again == {"settled": False} and quiet == stream.KEEP_ALIVE
    assert (named, started, ended, opened_seat, taken, not_theirs) == (True, True, True, True, True, False)


@pytest.mark.parametrize("theirs", [False, True], ids=["an open seat", "a seat of theirs"])
def test_a_member_s_round_stream_says_so_when_a_round_with_an_open_seat_or_one_of_theirs_is_discarded(as_learner, cloud, learner,
                                                                                                      other, theirs):
    held = allocations.open_allocation(other, "w1")
    seats = {"attack": {"username": other.username}, "defence": {"username": learner.username} if theirs else {"open": True}}
    made = lifecycle.create_round(held, None, "pvp", seats, other).round
    _, chunks = opened(as_learner, "/api/rounds/stream/")
    next(chunks)

    lifecycle.discard_round(made)

    assert next_state(chunks) == {"settled": False}


def test_a_member_s_round_stream_says_so_when_a_range_of_theirs_is_returned(as_learner, cloud, learner):
    held = allocations.open_allocation(learner, "w1")
    _, chunks = opened(as_learner, "/api/rounds/stream/")
    next(chunks)

    allocations.close_allocation(held, by=learner)

    assert next_state(chunks) == {"settled": False}
