import json
import threading
import time

import pytest
from django.db import connection
from django.utils import timezone

from telemetry import events as log
from telemetry import stream
from tests import rounds
from tests.shape import refused
from training.models import BotRun
from training.round import lifecycle

STREAM = "text/event-stream"


@pytest.fixture
def found(db):
    return rounds.opened(rounds.problem())


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(stream, "KEEP_ALIVE_SECONDS", 0.05)


def fields(chunk: str) -> dict:
    held: dict = {}
    for line in chunk.strip("\n").split("\n"):
        name, _, value = line.partition(": ")
        held[name or "comment"] = value
    return held


def opened(client, found, query="tail=true", **headers):
    answer = client.get(f"/api/rounds/{found.pk}/events/stream/?{query}", HTTP_ACCEPT=STREAM, **headers)
    return answer, (chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in answer.streaming_content)


def next_event(chunks) -> dict:
    for chunk in chunks:
        said = fields(chunk)
        if "data" in said and "event" not in said:
            return {"id": int(said["id"]), **json.loads(said["data"])}
    raise AssertionError("the stream ended before an event")


def test_the_stream_opens_on_the_newest_event_then_sends_each_later_event_with_its_id(as_staff, found, quick):
    first = log.append(found.pk, "round.started", {"ends_at": None})

    answer, chunks = opened(as_staff, found)
    opening = fields(next(chunks))
    later = log.append(found.pk, "player.joined", {"side": "attack", "client": "bot"})
    sent = next_event(chunks)

    assert answer.status_code == 200 and answer["Content-Type"].startswith(STREAM)
    assert answer["Cache-Control"] == "no-cache" and answer["X-Accel-Buffering"] == "no"
    assert opening["event"] == "state" and opening["id"] == str(first.pk) and opening["retry"] == "3000"
    assert json.loads(opening["data"]) == {"next": first.pk, "judged": False, "settled": False}
    assert sent["id"] == later.pk and sent["kind"] == "player.joined" and sent["body"] == {"side": "attack",
                                                                                           "client": "bot"}
    assert set(sent) == {"id", "kind", "at", "player_side", "body"}


def test_a_quiet_stream_sends_a_keep_alive_comment(as_staff, found, quick):
    answer, chunks = opened(as_staff, found)
    next(chunks)

    assert next(chunks) == stream.KEEP_ALIVE == ": keep-alive\n\n"


def test_a_stream_kept_awake_by_events_its_viewer_may_not_see_still_sends_its_keep_alive(as_staff, found, quick,
                                                                                         monkeypatch):
    woken = iter(range(100))

    def changed(*_):
        next(woken)
        time.sleep(0.01)
        return True

    monkeypatch.setattr(log, "wait_for_change", changed)
    answer, chunks = opened(as_staff, found)
    next(chunks)

    assert next(chunks) == stream.KEEP_ALIVE and next(chunks) == stream.KEEP_ALIVE


@pytest.mark.django_db(transaction=True)
def test_an_append_from_another_thread_wakes_the_waiting_stream_before_its_keep_alive(browser, staff, monkeypatch):
    assert stream.KEEP_ALIVE_SECONDS == 30.0
    monkeypatch.setattr(stream, "KEEP_ALIVE_SECONDS", 5.0)
    found = rounds.opened(rounds.problem())
    browser.force_authenticate(staff)
    answer, chunks = opened(browser, found)
    next(chunks)

    def later():
        time.sleep(0.2)
        log.append(found.pk, "player.joined", {"side": "defence", "client": "human"})
        connection.close()

    threading.Thread(target=later).start()
    began = time.monotonic()
    sent = next_event(chunks)

    assert sent["kind"] == "player.joined" and time.monotonic() - began < 2.0


def test_a_reconnect_resumes_after_the_last_event_id_the_browser_sends(as_staff, found, quick):
    seen = log.append(found.pk, "round.started", {"ends_at": None})
    missed = log.append(found.pk, "player.joined", {"side": "attack", "client": "bot"})

    answer, chunks = opened(as_staff, found, HTTP_LAST_EVENT_ID=str(seen.pk))
    opening = fields(next(chunks))

    assert opening["id"] == str(seen.pk) and next_event(chunks)["id"] == missed.pk


def test_a_settled_round_sends_what_is_left_and_a_settled_state_then_ends(as_staff, db):
    judged = rounds.opened(rounds.problem(), phase="ended", ended=timezone.now())
    judged.judged_at = timezone.now()
    judged.save(update_fields=["judged_at"])
    last = log.append(judged.pk, "round.judged", {})

    answer, chunks = opened(as_staff, judged, query="after=0")
    said = list(chunks)

    assert [fields(chunk).get("event", "") for chunk in said] == ["state", "", "state"]
    assert json.loads(fields(said[-1])["data"]) == {"next": last.pk, "judged": True, "settled": True}


def test_a_judged_round_whose_bot_is_still_playing_keeps_its_stream_open(as_staff, db, quick):
    judged = rounds.opened(rounds.problem(), phase="ended", ended=timezone.now())
    judged.judged_at = timezone.now()
    judged.save(update_fields=["judged_at"])
    BotRun.objects.create(player=rounds.playing(judged, "defence", bot_name="blue"), model="m", status="running")

    answer, chunks = opened(as_staff, judged)
    next(chunks)

    assert next(chunks) == stream.KEEP_ALIVE


def test_each_player_streams_only_its_side_s_kinds(browser, found, make_user, quick):
    attacker = make_user("red")
    rounds.playing(found, "attack", attacker)
    browser.force_authenticate(attacker)
    log.append(found.pk, "rule.applied", {"engine": "ids", "version": 1, "source": "console"}, player_side="defence")
    spent = log.append(found.pk, "origin.spent", {"ip": "5.188.10.10", "by": "deny", "spent_at": None},
                       player_side="attack")

    answer, chunks = opened(browser, found, query="after=0")
    next(chunks)

    assert next_event(chunks)["id"] == spent.pk


def test_a_learner_without_a_player_is_refused_the_stream(as_learner, found):
    refused(as_learner.get(f"/api/rounds/{found.pk}/events/stream/", HTTP_ACCEPT=STREAM), 403, "not_a_player")


def test_the_attacker_s_stream_reads_commands_and_mission_steps_each_time_it_wakes(browser, found, make_user, quick,
                                                                                    monkeypatch):
    attacker = make_user("red")
    rounds.playing(found, "attack", attacker)
    browser.force_authenticate(attacker)
    read: list[str] = []
    monkeypatch.setattr(lifecycle, "read_on_demand", lambda round_, what: read.append(what))

    answer, chunks = opened(browser, found)
    next(chunks)
    next(chunks)

    assert read[:4] == [lifecycle.COMMANDS_READ, lifecycle.MISSIONS_NOTED] * 2


def test_forgetting_a_round_drops_its_change_count_and_leaves_the_other_rounds(db):
    log.tell(43)
    log.tell(44)

    log.forget([43])

    assert log.generation(43) == 0 and log.generation(44) == 1
    log.forget([44])


def test_an_append_tells_the_round_s_streams_only_once_it_is_committed(db, django_capture_on_commit_callbacks):
    seen = log.generation(41)

    with django_capture_on_commit_callbacks(execute=True):
        log.append(41, "round.started", {"ends_at": None})
        assert log.generation(41) == seen

    assert log.generation(41) == seen + 1 and log.generation(42) == 0
    assert log.wait_for_change(41, seen, 0.0) is True and log.wait_for_change(41, seen + 1, 0.01) is False
