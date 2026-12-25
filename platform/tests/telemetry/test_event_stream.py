import http.client
import json
import shlex
import signal
import threading
import time
from itertools import islice
from pathlib import Path

import pytest
import waitress
from django.core.handlers.wsgi import WSGIRequest
from django.db import connection
from django.utils import timezone
from waitress import wasyncore
from waitress.adjustments import Adjustments

from cr.changes import Changes
from telemetry import events as log
from telemetry import stream
from tests import rounds
from tests.shape import refused
from training.models import BotRun, Round
from training.round import lifecycle

ENTRYPOINT = Path(__file__).resolve().parents[2] / "entrypoint.sh"
JOINED = ("player.joined", {"side": "attack", "client": "bot"})
STARTED = ("round.started", {"ends_at": None})


@pytest.fixture
def found(db):
    return rounds.opened(rounds.problem())


@pytest.fixture
def judged(db):
    made = rounds.opened(rounds.problem(), phase="ended", ended=timezone.now())
    made.judged_at = timezone.now()
    made.save(update_fields=["judged_at"])
    return made


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(stream, "KEEP_ALIVE_SECONDS", 0.05)


@pytest.fixture(autouse=True)
def no_stream_waits_for_ever():
    def over(*given):
        raise TimeoutError("the stream sent nothing for 20 seconds")

    before = signal.signal(signal.SIGALRM, over)
    signal.alarm(20)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, before)


def feed(client, found, query=""):
    return client.get(f"/api/rounds/{found.pk}/events/?{query}")


def opened(client, found, query="tail=true", **headers):
    answer = client.get(f"/api/rounds/{found.pk}/events/stream/?{query}", HTTP_ACCEPT="text/event-stream", **headers)
    return answer, (chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in answer.streaming_content)


def fields(chunk):
    return dict(line.split(": ", 1) for line in chunk.strip("\n").split("\n"))


def test_the_feed_goes_on_from_a_cursor_or_starts_at_the_newest_event_and_says_once_the_round_is_judged(as_staff, found, judged):
    first, last = log.append(found.pk, *STARTED), log.append(found.pk, *JOINED)
    log.append(judged.pk, *STARTED)

    page = feed(as_staff, found).json()

    assert [(event["id"], event["kind"], event["body"]) for event in page["events"]] == [(first.pk, *STARTED), (last.pk, *JOINED)]
    assert [event["id"] for event in feed(as_staff, found, f"after={first.pk}").json()["events"]] == [last.pk]
    assert [event["id"] for event in feed(as_staff, found, "kinds=round.started,round.ended").json()["events"]] == [first.pk]
    assert feed(as_staff, found, "tail=true").json() == {"events": [], "next": last.pk, "more": False, "judged": False}
    assert feed(as_staff, judged, "tail=true").json()["judged"] is True


@pytest.mark.parametrize("query, code, path", [
    ("after=-1", "min_value", "after"), ("after=soon", "invalid", "after"), ("kinds=round.paused", "invalid", "kinds")])
def test_a_feed_query_it_cannot_follow_is_refused_by_its_field(as_staff, found, query, code, path):
    refused(feed(as_staff, found, query), 400, code, path=path)


@pytest.mark.parametrize("route", ["events/", "events/stream/"])
def test_a_learner_who_does_not_play_in_the_round_reads_none_of_its_events(as_learner, learner, found, judged, route):
    rounds.playing(judged, "attack", learner)

    refused(as_learner.get(f"/api/rounds/{found.pk}/{route}", HTTP_ACCEPT="*/*"), 403, "not_a_player")


def test_the_stream_opens_on_the_newest_event_and_sends_each_later_one_of_its_round_and_side(browser, found, judged, learner, quick,
                                                                                             monkeypatch):
    rounds.playing(found, "attack", learner)
    browser.force_authenticate(learner)
    read = []
    monkeypatch.setattr(lifecycle, "read_on_demand", lambda round_, what: read.append((round_.pk, what)))
    first = log.append(found.pk, *STARTED)

    answer, chunks = opened(browser, found)
    opening = fields(next(chunks))
    log.append(judged.pk, *JOINED)
    log.append(found.pk, "rule.applied", {"engine": "ids", "version": 1, "source": "console"}, player_side="defence")
    later = log.append(found.pk, *JOINED)
    sent = fields(next(chunks))

    assert (answer["Cache-Control"], answer["X-Accel-Buffering"]) == ("no-cache", "no")
    assert (opening["event"], opening["id"], opening["retry"]) == ("state", str(first.pk), "3000")
    assert json.loads(opening["data"]) == {"next": first.pk, "judged": False, "settled": False}
    assert (sent["id"], json.loads(sent["data"])["kind"], json.loads(sent["data"])["body"]) == (str(later.pk), *JOINED)
    assert next(chunks) == next(chunks) == ": keep-alive\n\n"
    assert read == [(found.pk, lifecycle.COMMANDS_READ), (found.pk, lifecycle.MISSIONS_NOTED)] * 3


def test_a_stream_woken_all_the_time_by_events_its_viewer_may_not_see_still_sends_its_keep_alive(as_staff, found, quick, monkeypatch):
    monkeypatch.setattr(log, "wait_for_change", lambda *given: time.sleep(0.01) or True)

    _, chunks = opened(as_staff, found)
    next(chunks)

    assert next(chunks) == next(chunks) == stream.KEEP_ALIVE


def test_a_reconnected_stream_sends_what_it_missed_and_ends_once_the_round_is_judged(as_staff, judged):
    seen, missed = log.append(judged.pk, *STARTED), log.append(judged.pk, "round.judged", {})

    _, chunks = opened(as_staff, judged, HTTP_LAST_EVENT_ID=str(seen.pk))
    opening, sent, last = map(fields, chunks)

    assert (opening["id"], sent["id"]) == (str(seen.pk), str(missed.pk))
    assert json.loads(last["data"]) == {"next": missed.pk, "judged": True, "settled": True}


def test_a_judged_round_whose_bot_still_plays_keeps_its_stream_open(as_staff, judged, quick):
    BotRun.objects.create(player=rounds.playing(judged, "defence", bot_name="blue"), model="m", status="running")

    _, chunks = opened(as_staff, judged)
    next(chunks)

    assert next(chunks) == stream.KEEP_ALIVE


@pytest.mark.django_db(transaction=True)
def test_an_event_from_another_thread_wakes_a_waiting_stream_that_holds_no_database_connection(as_staff, monkeypatch):
    monkeypatch.setattr(stream, "KEEP_ALIVE_SECONDS", 5.0)
    closed = []
    monkeypatch.setattr(connection, "close", lambda: closed.append(True))
    found = rounds.opened(rounds.problem())
    _, chunks = opened(as_staff, found)
    next(chunks)

    def join():
        log.append(found.pk, *JOINED)
        connection.close()

    later = threading.Timer(0.2, join)
    began = time.monotonic()
    later.start()
    sent = fields(next(chunks))
    later.join()

    assert json.loads(sent["data"])["kind"] == JOINED[0] and time.monotonic() - began < 2.0
    assert closed


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("side", ["attack", "defence"])
def test_a_stream_ends_when_its_round_is_deleted_whichever_side_reads_it(browser, learner, side):
    made = rounds.opened(rounds.problem(), phase="created")
    rounds.playing(made, side, learner)
    browser.force_authenticate(learner)
    _, chunks = opened(browser, made)
    next(chunks)

    def discard():
        lifecycle.discard_round(made)
        connection.close()

    deleted = threading.Timer(0.2, discard)
    began = time.monotonic()
    deleted.start()
    with pytest.raises(Round.DoesNotExist):
        next(chunks)
    deleted.join()

    assert time.monotonic() - began < 2.0


def test_a_stream_ends_once_its_reader_has_left_and_reads_nothing_more_for_it(browser, found, learner, quick, monkeypatch):
    rounds.playing(found, "attack", learner)
    browser.force_authenticate(learner)
    read, left = [], []
    monkeypatch.setattr(stream, "LOOK_SECONDS", 0.01)
    monkeypatch.setattr(lifecycle, "read_on_demand", lambda round_, what: read.append(what))

    _, chunks = opened(browser, found, **{stream.READER_LEFT: lambda: bool(left)})
    next(chunks)
    still = next(chunks)
    read.clear()
    left.append(True)

    assert still == stream.KEEP_ALIVE and list(islice(chunks, 5)) == [] and read == []


@pytest.fixture
def served():
    changes = Changes()

    def app(environ, start_response):
        if environ["PATH_INFO"] == "/plain/":
            start_response("200 OK", [("Content-Length", "5")])
            return [b"plain"]
        start_response("200 OK", [("Content-Type", stream.MEDIA_TYPE)])
        frames = stream.watched(WSGIRequest(environ), lambda: {"settled": False}, lambda: changes.seen("one"),
                                lambda since, seconds: changes.wait("one", since, seconds))
        return (frame.encode() for frame in frames)

    [line] = [line for line in ENTRYPOINT.read_text().replace("\\\n", " ").splitlines() if "waitress-serve" in line]
    options, _ = Adjustments.parse_args(shlex.split(line)[2:])
    given = {name: value for name, value in options.items() if name not in ("help", "call")}
    server = waitress.create_server(app, **{**given, "listen": "127.0.0.1:0", "threads": 1})
    running = threading.Thread(target=server.run)
    running.start()
    yield lambda path: asked_of(server.effective_port, path)
    server.trigger.pull_trigger(lambda: wasyncore.close_all(server._map))
    running.join(5)
    server.task_dispatcher.shutdown(timeout=1)


def asked_of(port, path):
    held = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    held.request("GET", path)
    return held, held.getresponse()


def test_the_server_as_it_is_started_gives_the_thread_of_a_closed_stream_to_the_next_request(served):
    reader, answer = served("/stream/")
    assert answer.readline().startswith(b"retry:")

    answer.close()
    reader.close()
    began = time.monotonic()
    _, plain = served("/plain/")

    assert plain.read() == b"plain" and time.monotonic() - began < 5.0
