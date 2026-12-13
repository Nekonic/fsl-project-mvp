from rest_framework.views import APIView

from training.round import lifecycle

ALERTS_READ = lifecycle.ALERTS_READ
ATTACK_READS = lifecycle.ATTACK_READS


class RoundAPIView(APIView):
    reads_on_demand: tuple[str, ...] = ()
    needs_reads: tuple[str, ...] = ()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        for what in self.reads_on_demand:
            lifecycle.read_on_demand(request.round, what)
        for what in self.needs_reads:
            lifecycle.refuse_if_unread(request.round, what)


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
