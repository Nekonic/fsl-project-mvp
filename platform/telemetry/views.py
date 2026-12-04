from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from telemetry import waf_log
from telemetry import alerts as alert_feed
from telemetry import events as log
from telemetry import serializers
from training.round import auth
from training.round.views_catch_up import ALERTS_READ, CatchingUpView


class RoundEvents(CatchingUpView):
    authentication_classes = auth.ROUND_AUTHENTICATION
    permission_classes = [auth.InRound]

    @extend_schema(tags=["match"], parameters=[serializers.Cursor], responses=serializers.Page,
                   operation_id="round_events")
    def get(self, request, round_id: int):
        given = serializers.Cursor(data=request.query_params)
        given.is_valid(raise_exception=True)
        viewer = log.Viewer(sides=frozenset(player.side for player in request.players),
                            staff=bool(getattr(request.user, "is_staff", False)), operator=request.operator)
        asked = given.validated_data
        page = (log.newest(request.round.pk, asked["after"]) if asked["tail"]
                else log.after(request.round.pk, asked["after"], viewer, kinds=asked.get("kinds")))
        return Response(serializers.Page({"events": page.events, "next": page.next, "more": page.more,
                                          "judged": request.round.judged_at is not None}).data)


def given(serializer, data):
    checked = serializer(data=data)
    checked.is_valid(raise_exception=True)
    return checked.validated_data


class DefenceView(CatchingUpView):
    authentication_classes = auth.ROUND_AUTHENTICATION
    permission_classes = [auth.IsPlayer("defence")]


class Alerts(DefenceView):
    needs_reads = (ALERTS_READ,)

    @extend_schema(tags=["defence"], parameters=[serializers.AlertQuery], responses=serializers.Alerts,
                   operation_id="defence_alerts")
    def get(self, request, round_id: int):
        asked = given(serializers.AlertQuery, request.query_params)
        page = alert_feed.alert_page(request.round, asked["after"], asked.get("before"), asked.get("engine", ""),
                                     asked.get("rule", ""), asked.get("src", ""))
        return Response(serializers.Alerts(page).data)


class Traffic(DefenceView):
    @extend_schema(tags=["defence"], parameters=[serializers.TrafficQuery], responses=serializers.Traffic,
                   operation_id="defence_traffic")
    def get(self, request, round_id: int):
        asked = given(serializers.TrafficQuery, request.query_params)
        return Response(serializers.Traffic(waf_log.traffic(request.round, asked["after"])).data)
