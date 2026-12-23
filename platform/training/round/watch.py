from __future__ import annotations

from django.http import HttpRequest, StreamingHttpResponse

from telemetry import stream
from training.content import checks
from training.models import Allocation
from training.round import allocation as allocations
from training.round import deadlines

MEDIA_TYPE = stream.MEDIA_TYPE


def allocation_settled(held: Allocation) -> bool:
    return held.closed is not None and not checks.still_running(held.pk)


def allocation_state(held: Allocation) -> dict[str, bool]:
    held.refresh_from_db()
    return {"ready": allocations.ready(held), "closed": held.closed is not None,
            "settled": allocation_settled(held)}


def allocation_stream(request: HttpRequest, held: Allocation) -> StreamingHttpResponse:
    return stream.answered(stream.watched(request, lambda: allocation_state(held),
                                          lambda: deadlines.allocation_seen(held),
                                          lambda since, seconds: deadlines.wait_for_allocation(held, since, seconds)))


def range_stream(request: HttpRequest) -> StreamingHttpResponse:
    return stream.answered(stream.watched(request, lambda: {"settled": False}, deadlines.range_seen,
                                          deadlines.wait_for_range))


def rounds_stream(request: HttpRequest, user_id: int) -> StreamingHttpResponse:
    return stream.answered(stream.watched(request, lambda: {"settled": False}, lambda: deadlines.rounds_seen(user_id),
                                          lambda since, seconds: deadlines.wait_for_rounds(user_id, since, seconds)))
