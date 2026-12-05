from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from training.models import MISTAKE_KINDS


OBJECTIVE_STATES = [("kept", "kept"), ("lost", "lost")]


class DefenceBrief(serializers.Serializer):
    title = serializers.CharField()
    summary = serializers.CharField()
    body = serializers.CharField()


class DefenceTarget(serializers.Serializer):
    public_url = serializers.CharField()
    hosts = serializers.ListField(child=serializers.CharField())


class ObjectiveState(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    state = serializers.ChoiceField(choices=OBJECTIVE_STATES)
    seen = serializers.BooleanField(allow_null=True)
    penalty = serializers.BooleanField()


class MistakeCase(serializers.Serializer):
    case = serializers.CharField()
    title = serializers.CharField()


class MistakeMade(serializers.Serializer):
    kinds = serializers.ListField(child=serializers.ChoiceField(choices=MISTAKE_KINDS))
    engine = serializers.ChoiceField(choices=[("ids", "ids"), ("waf", "waf")])
    test = serializers.IntegerField(allow_null=True)
    at = serializers.DateTimeField()
    cases = MistakeCase(many=True)
    addresses = serializers.ListField(child=serializers.CharField())


class Mistakes(serializers.Serializer):
    counted = serializers.BooleanField()
    allowed = serializers.IntegerField()
    left = serializers.IntegerField()
    made = MistakeMade(many=True)


class Version(serializers.Serializer):
    version = serializers.IntegerField()


class DefenceState(serializers.Serializer):
    round = serializers.IntegerField()
    matchup = serializers.CharField()
    phase = serializers.CharField()
    started = serializers.DateTimeField(allow_null=True)
    ends_at = serializers.DateTimeField(allow_null=True)
    end_reason = serializers.CharField()
    brief = DefenceBrief()
    target = DefenceTarget()
    objectives = ObjectiveState(many=True)
    ids = Version()
    waf = Version()
    alerts_total = serializers.IntegerField()
    mistakes = Mistakes()


class AppliedVersion(serializers.Serializer):
    version = serializers.IntegerField()
    applied_at = serializers.DateTimeField(source="shown_from", allow_null=True)
    tested = serializers.IntegerField(source="tested_id", allow_null=True)
    same_as_tested = serializers.BooleanField()
    sha = serializers.CharField()
    source = serializers.ChoiceField(choices=[(source, source) for source in ("setup", "console", "terminal")])


class WafFile(serializers.Serializer):
    path = serializers.CharField()
    text = serializers.CharField(trim_whitespace=False, allow_blank=True)


class VersionFiles(AppliedVersion):
    files = serializers.SerializerMethodField()

    @extend_schema_field(WafFile(many=True))
    def get_files(self, made) -> list[dict]:
        return WafFile([{"path": path, "text": text} for path, text in made.files.items()], many=True).data


class AnalystSsh(serializers.Serializer):
    host = serializers.CharField()
    port = serializers.IntegerField()
    user = serializers.CharField()
    private_key = serializers.CharField()
    expires_at = serializers.DateTimeField(allow_null=True)
    target_host = serializers.CharField()
    target_user = serializers.CharField()


class DefenceTerminal(serializers.Serializer):
    ws_url = serializers.CharField(allow_null=True)
    ssh = AnalystSsh(allow_null=True)


class KibanaSpace(serializers.Serializer):
    space_url = serializers.CharField()
