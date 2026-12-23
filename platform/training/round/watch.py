from __future__ import annotations

from django.http import StreamingHttpResponse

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


def allocation_stream(held: Allocation) -> StreamingHttpResponse:
    return stream.answered(stream.watched(lambda: allocation_state(held), lambda: deadlines.allocation_seen(held),
                                          lambda since, seconds: deadlines.wait_for_allocation(held, since, seconds)))


def range_stream() -> StreamingHttpResponse:
    return stream.answered(stream.watched(lambda: {"settled": False}, deadlines.range_seen, deadlines.wait_for_range))


def rounds_stream(user_id: int) -> StreamingHttpResponse:
    return stream.answered(stream.watched(lambda: {"settled": False}, lambda: deadlines.rounds_seen(user_id),
                                          lambda since, seconds: deadlines.wait_for_rounds(user_id, since, seconds)))
