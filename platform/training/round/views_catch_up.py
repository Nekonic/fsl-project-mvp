from rest_framework.views import APIView

from training.round import lifecycle
from training.round.reading import catch_up

ALERTS_READ = lifecycle.ALERTS_READ


class CatchingUpView(APIView):
    needs_reads: tuple[str, ...] = ()
    reads_logs = True
    waits_for_spend = True

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if self.reads_logs:
            catch_up(request, waits_for_spend=self.waits_for_spend)
        for what in self.needs_reads:
            lifecycle.refuse_if_unread(request.round, what)


def given(serializer, data):
    checked = serializer(data=data)
    checked.is_valid(raise_exception=True)
    return checked.validated_data


def end_if_all_objectives_lost(request) -> None:
    lifecycle.end_if_all_objectives_lost(request.round)
