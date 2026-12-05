from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from training.models import MISTAKE_KINDS

UNTESTED = [(reason, reason) for reason in ("tool_case", "not_recorded")]

OBJECTIVE_STATES = [("kept", "kept"), ("lost", "lost")]


class Text(serializers.Serializer):
    text = serializers.CharField(allow_blank=True, trim_whitespace=False, max_length=200000)


class IdsTest(Text):
    cases = serializers.ListField(child=serializers.CharField(max_length=100), required=False, max_length=200)


class WafFilesGiven(serializers.Serializer):
    files = serializers.DictField(child=serializers.CharField(allow_blank=True, trim_whitespace=False,
                                                              max_length=200000))


class WafTest(WafFilesGiven):
    cases = serializers.ListField(child=serializers.CharField(max_length=100), required=False, max_length=200)


class WafApply(WafFilesGiven):
    base_version = serializers.IntegerField(min_value=0)
    tested = serializers.IntegerField(min_value=1, required=False, allow_null=True)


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


class TestMistake(serializers.Serializer):
    kinds = serializers.ListField(child=serializers.ChoiceField(choices=MISTAKE_KINDS))
    counted = serializers.BooleanField()
    left = serializers.IntegerField()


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


class ProbeCase(serializers.Serializer):
    case = serializers.CharField()
    malicious = serializers.BooleanField()
    recorded = serializers.BooleanField()
    tool_case = serializers.BooleanField()


class IdsRules(serializers.Serializer):
    text = serializers.CharField(trim_whitespace=False)
    path = serializers.CharField()
    version = serializers.IntegerField()
    recorded = serializers.BooleanField()
    tested = serializers.IntegerField(allow_null=True)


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


class RuleError(serializers.Serializer):
    path = serializers.CharField()
    code = serializers.CharField()
    line = serializers.IntegerField(allow_null=True)
    message = serializers.CharField()


class RuleCheck(serializers.Serializer):
    ok = serializers.BooleanField()
    errors = RuleError(many=True)


class ProbeAlert(serializers.Serializer):
    rule = serializers.CharField()
    signature = serializers.CharField()


class RefusedRequest(serializers.Serializer):
    method = serializers.CharField()
    host = serializers.CharField(allow_null=True)
    path = serializers.CharField()
    body = serializers.CharField(allow_null=True)


class ReplayedCase(serializers.Serializer):
    case = serializers.CharField()
    title = serializers.CharField(required=False)
    malicious = serializers.BooleanField()
    alerted = serializers.BooleanField()
    refused = serializers.BooleanField(allow_null=True)
    corroborated = serializers.BooleanField(allow_null=True)
    expect = serializers.CharField(required=False, allow_null=True)
    alerts = ProbeAlert(many=True)
    recorded_run = serializers.BooleanField()
    kind = serializers.ChoiceField(choices=["attack", "tool", "probe", "benign"])
    sent = serializers.BooleanField(default=False)
    denied = serializers.BooleanField(default=False)
    request = RefusedRequest(required=False)


class UntestedCase(serializers.Serializer):
    case = serializers.CharField()
    title = serializers.CharField(required=False)
    reason = serializers.ChoiceField(choices=UNTESTED)


class Change(serializers.Serializer):
    case = serializers.CharField()
    title = serializers.CharField(required=False)
    was = serializers.BooleanField()
    now = serializers.BooleanField()
    was_denied = serializers.BooleanField(default=False)
    now_denied = serializers.BooleanField(default=False)


class PassedRequest(serializers.Serializer):
    method = serializers.CharField()
    host = serializers.CharField(allow_null=True)
    path = serializers.CharField()
    count = serializers.IntegerField()


class AttackerRequestLine(serializers.Serializer):
    method = serializers.CharField()
    host = serializers.CharField(allow_null=True)
    path = serializers.CharField()
    outcome = serializers.ChoiceField(choices=["refused", "denied", "passed"])
    count = serializers.IntegerField()


class AttackerRequests(serializers.Serializer):
    count = serializers.IntegerField(default=0)
    replayed = serializers.IntegerField()
    refused = serializers.IntegerField()
    origin_denied = serializers.IntegerField(default=0)
    passed = serializers.IntegerField(default=0)
    tool_runs = serializers.IntegerField(default=0)
    passed_requests = PassedRequest(many=True, default=list)
    lines = AttackerRequestLine(many=True, default=list)
    rest = serializers.IntegerField(default=0)


class CaseCount(serializers.Serializer):
    count = serializers.IntegerField()
    refused = serializers.IntegerField()
    alerted = serializers.IntegerField()
    denied = serializers.IntegerField(default=0)
    passed = serializers.IntegerField(default=0)


class RequestSummary(serializers.Serializer):
    count = serializers.IntegerField()
    refused = serializers.IntegerField()
    denied = serializers.IntegerField()
    passed = serializers.IntegerField()


class AttackerSummary(RequestSummary):
    untested = serializers.IntegerField(default=0)


class CaseSummary(RequestSummary):
    alerted = serializers.IntegerField()


class ToolRunSummary(serializers.Serializer):
    count = serializers.IntegerField()
    denied = serializers.IntegerField()
    untested = serializers.IntegerField()


class RuleTestSummary(serializers.Serializer):
    attack_cases = CaseSummary()
    tool_cases = CaseSummary()
    probe_cases = CaseSummary()
    benign_cases = CaseSummary()
    attacker_requests = AttackerSummary()
    tool_runs = ToolRunSummary(required=False)


class ToolRuns(serializers.Serializer):
    tool = serializers.CharField()
    runs = serializers.IntegerField()
    denied = serializers.IntegerField(default=0)


class RuleTestResult(serializers.Serializer):
    test = serializers.IntegerField()
    running = serializers.BooleanField()
    ok = serializers.BooleanField()
    passed = serializers.BooleanField()
    failed_benign = serializers.ListField(child=serializers.CharField())
    untested_benign = serializers.ListField(child=serializers.CharField())
    denied_customers = serializers.ListField(child=serializers.CharField())
    mistake = TestMistake(allow_null=True)
    after_end = serializers.BooleanField(required=False)
    errors = RuleError(many=True)
    cases = ReplayedCase(many=True)
    untested = UntestedCase(many=True)
    against_applied = Change(many=True)
    attacker_requests = AttackerRequests(required=False)
    attack_cases = CaseCount(required=False)
    probe_cases = CaseCount(required=False)
    summary = RuleTestSummary(required=False)
    untested_tools = ToolRuns(many=True, required=False)


class WafApplied(serializers.Serializer):
    version = serializers.IntegerField()
    applied_at = serializers.DateTimeField()
    same_as_tested = serializers.BooleanField()
    sha = serializers.CharField()


class WafRead(serializers.Serializer):
    files = WafFile(many=True)
    sha = serializers.CharField()
    version = serializers.IntegerField()
    recorded = serializers.BooleanField()
    tested = serializers.IntegerField(allow_null=True)
    rule_engine = serializers.ChoiceField(choices=[(mode, mode) for mode in ("On", "Off", "DetectionOnly")])
    checked = serializers.BooleanField()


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
