import json

from rest_framework import renderers
from rest_framework.views import APIView

from training.models import Round
from training.round import bot_runs, lifecycle, watch

ALERTS_READ = lifecycle.ALERTS_READ
ATTACK_READS = lifecycle.ATTACK_READS


class RoundAPIView(APIView):
    reads_on_demand: tuple[str, ...] = ()
    reads_behind: tuple[str, ...] = ()
    needs_reads: tuple[str, ...] = ()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        for what in self.reads_on_demand:
            lifecycle.read_on_demand(request.round, what, wait=what in self.needs_reads)
        for what in self.reads_behind:
            lifecycle.start_reading(request.round, what)
        for what in self.needs_reads:
            lifecycle.refuse_if_unread(request.round, what)


class EventStreamRenderer(renderers.BaseRenderer):
    media_type = watch.MEDIA_TYPE
    format = "sse"
    charset = "utf-8"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return json.dumps(data).encode("utf-8")


def given(serializer, data):
    checked = serializer(data=data)
    checked.is_valid(raise_exception=True)
    return checked.validated_data


def end_if_due(request) -> None:
    lifecycle.end_if_due(request.round)


def observe_then_end(request) -> None:
    lifecycle.after_attack(request.round)


def read_for_the_attacker(request) -> None:
    for what in lifecycle.ATTACK_READS:
        lifecycle.read_on_demand(request.round, what)


def still_running(found) -> bool:
    found.refresh_from_db(fields=["phase"])
    return found.phase == lifecycle.RUNNING


def judged(found) -> bool:
    return Round.objects.filter(pk=found.pk).exclude(judged_at=None).exists()


def settled(found) -> bool:
    return judged(found) and bot_runs.settled(found)
