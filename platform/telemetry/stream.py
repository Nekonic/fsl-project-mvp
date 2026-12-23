from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from time import monotonic

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.http import HttpRequest, StreamingHttpResponse

from telemetry import events as log

MEDIA_TYPE = "text/event-stream"
KEEP_ALIVE_SECONDS = 30.0
LOOK_SECONDS = 1.0
READER_LEFT = "waitress.client_disconnected"
RETRY_MS = 3000
KEEP_ALIVE = ": keep-alive\n\n"
STATE = "state"


def frame(data: Mapping, event: str = "", ident: int | None = None) -> str:
    lines = [f"event: {event}"] if event else []
    if ident is not None:
        lines.append(f"id: {ident}")
    lines.append("data: " + json.dumps(data, cls=DjangoJSONEncoder, separators=(",", ":"), ensure_ascii=False))
    return "\n".join(lines) + "\n\n"


def state(cursor: int, judged: bool, settled: bool) -> str:
    return frame({"next": cursor, "judged": judged, "settled": settled}, STATE, cursor)


def resting() -> None:
    if not connection.in_atomic_block:
        connection.close()


def reader_left(request: HttpRequest) -> bool:
    asked = request.META.get(READER_LEFT)
    return asked is not None and asked()


def changed(request: HttpRequest, wait: Callable[[float], bool], seconds: float) -> bool:
    until = monotonic() + seconds
    while not reader_left(request) and (left := until - monotonic()) > 0:
        if wait(min(LOOK_SECONDS, left)):
            return True
    return False


def answered(frames: Iterator[str]) -> StreamingHttpResponse:
    answer = StreamingHttpResponse(frames, content_type=f"{MEDIA_TYPE}; charset=utf-8")
    answer["Cache-Control"] = "no-cache"
    answer["X-Accel-Buffering"] = "no"
    return answer


def followed(request: HttpRequest, round_id: int, cursor: int, viewer: log.Viewer, judged: Callable[[], bool],
             settled: Callable[[], bool], shown: Callable[[dict], Mapping],
             woken: Callable[[], None]) -> Iterator[str]:
    yield f"retry: {RETRY_MS}\n" + state(cursor, judged(), False)
    said = monotonic()
    while True:
        seen = log.generation(round_id)
        page = log.after(round_id, cursor, viewer)
        for event in page.events:
            cursor = event["id"]
            yield frame(shown(event), ident=cursor)
            said = monotonic()
        if page.more:
            continue
        if settled():
            yield state(cursor, True, True)
            return
        resting()
        changed(request, lambda seconds: log.wait_for_change(round_id, seen, seconds),
                said + KEEP_ALIVE_SECONDS - monotonic())
        if reader_left(request):
            return
        woken()
        if monotonic() - said >= KEEP_ALIVE_SECONDS:
            yield KEEP_ALIVE
            said = monotonic()


def watched(request: HttpRequest, state: Callable[[], Mapping], seen: Callable[[], object],
            wait: Callable[[object, float], bool]) -> Iterator[str]:
    opening = f"retry: {RETRY_MS}\n"
    while True:
        since = seen()
        said = state()
        yield opening + frame(said, STATE)
        opening = ""
        if said.get("settled"):
            return
        resting()
        while not changed(request, lambda seconds: wait(since, seconds), KEEP_ALIVE_SECONDS):
            if reader_left(request):
                return
            yield KEEP_ALIVE
