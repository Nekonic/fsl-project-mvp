from drf_spectacular.utils import extend_schema
from rest_framework.response import Response

from training.defence import kibana_gate, serializers
from training.defence import rules as service
from training.defence import terminal as defence_terminal
from training.round import auth
from training.round.views_catch_up import CatchingUpView

TAGS = ["defence"]
IDS, WAF = "ids", "waf"


class DefenceView(CatchingUpView):
    authentication_classes = auth.ROUND_AUTHENTICATION
    permission_classes = [auth.IsPlayer("defence")]


class State(DefenceView):
    @extend_schema(tags=TAGS, responses=serializers.DefenceState, operation_id="defence_state")
    def get(self, request, round_id: int):
        return Response(serializers.DefenceState(service.state(request.round)).data)


class IdsVersions(DefenceView):
    @extend_schema(tags=TAGS, responses=serializers.AppliedVersion(many=True), operation_id="defence_ids_versions")
    def get(self, request, round_id: int):
        return Response(serializers.AppliedVersion(service.versions(request.round, IDS), many=True).data)


class WafVersions(DefenceView):
    @extend_schema(tags=TAGS, responses=serializers.AppliedVersion(many=True), operation_id="defence_waf_versions")
    def get(self, request, round_id: int):
        return Response(serializers.AppliedVersion(service.versions(request.round, WAF), many=True).data)


class IdsVersion(DefenceView):
    @extend_schema(tags=TAGS, responses=serializers.VersionFiles, operation_id="defence_ids_version")
    def get(self, request, round_id: int, version: int):
        return Response(serializers.VersionFiles(service.version(request.round, IDS, version)).data)


class WafVersion(DefenceView):
    @extend_schema(tags=TAGS, responses=serializers.VersionFiles, operation_id="defence_waf_version")
    def get(self, request, round_id: int, version: int):
        return Response(serializers.VersionFiles(service.version(request.round, WAF, version)).data)


class WafTerminal(DefenceView):
    reads_logs = False

    @extend_schema(tags=TAGS, responses=serializers.DefenceTerminal, operation_id="defence_waf_terminal")
    def get(self, request, round_id: int):
        shown = defence_terminal.terminal(request.round, request.player)
        return Response(serializers.DefenceTerminal(auth.with_jump_host(request, shown)).data)


class IdsTerminal(DefenceView):
    reads_logs = False

    @extend_schema(tags=TAGS, responses=serializers.DefenceTerminal, operation_id="defence_ids_terminal")
    def get(self, request, round_id: int):
        shown = defence_terminal.terminal(request.round, request.player, defence_terminal.IDS)
        return Response(serializers.DefenceTerminal(auth.with_jump_host(request, shown)).data)


class Kibana(DefenceView):
    @extend_schema(tags=TAGS, responses=serializers.KibanaSpace, operation_id="defence_kibana")
    def get(self, request, round_id: int):
        return Response(serializers.KibanaSpace(kibana_gate.kibana_space(request.round)).data)
