from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from training.content.checks import CODES as CHECK_CODES
from training.content.checks import NOTES as CHECK_NOTES
from training.content.checks import STATES as CHECK_STATES
from training.content.problems import matchups_of
from training.content.trials import ENGINES as TRIED_ENGINES
from training.content.trials import KINDS as TRIED_KINDS
from training.content.trials import STATES as TRY_STATES
from training.models import PROBLEM_SIDES


class MissionStep(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    check = serializers.CharField()


class RoundSetup(serializers.Serializer):
    posture = serializers.CharField(allow_null=True, required=False)
    time_limit_s = serializers.IntegerField(allow_null=True, required=False)
    bot_steps = serializers.ListField(child=serializers.CharField(), required=False)
    missions = MissionStep(many=True, allow_null=True, required=False)


class InlinePosture(serializers.Serializer):
    name = serializers.CharField()
    suricata_rules = serializers.CharField(allow_blank=True, default="")
    waf_files = serializers.DictField(child=serializers.CharField(allow_blank=True, trim_whitespace=False))
    revision = serializers.IntegerField(required=False)


class ProblemFields(serializers.Serializer):
    wargame = serializers.CharField()
    side = serializers.ChoiceField(choices=PROBLEM_SIDES)
    title = serializers.CharField()
    summary = serializers.CharField(allow_blank=True, default="")
    body = serializers.CharField(allow_blank=True, default="")
    published = serializers.BooleanField(default=False)


class StoredProblemFields(ProblemFields):
    id = serializers.IntegerField()
    revision = serializers.IntegerField()
    author = serializers.CharField(allow_null=True)
    updated = serializers.DateTimeField()


class Document(serializers.Serializer):
    problem = ProblemFields()
    round = RoundSetup(allow_null=True, required=False)
    start_posture = InlinePosture(allow_null=True, required=False)


class StoredDocument(Document):
    problem = StoredProblemFields()


class RevisedDocument(Document):
    base_revision = serializers.IntegerField()


class StaffProblem(serializers.Serializer):
    id = serializers.IntegerField()
    wargame = serializers.CharField(source="wargame_id")
    side = serializers.CharField()
    title = serializers.CharField()
    published = serializers.BooleanField()
    revision = serializers.IntegerField()
    updated = serializers.DateTimeField()


class Posture(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    wargame = serializers.CharField(source="wargame_id")
    name = serializers.CharField()
    suricata_rules = serializers.CharField(allow_blank=True, default="")
    waf_files = serializers.DictField(child=serializers.CharField(allow_blank=True, trim_whitespace=False))
    revision = serializers.IntegerField(read_only=True)


class RevisedPosture(Posture):
    base_revision = serializers.IntegerField(write_only=True)


class WargameFields(serializers.Serializer):
    name = serializers.CharField()
    lead = serializers.CharField(allow_blank=True, required=False, default="")
    about = serializers.CharField(allow_blank=True, required=False, default="")


class WargameExport(serializers.Serializer):
    wargame = WargameFields()
    document = serializers.DictField()


class RevisedWargame(WargameExport):
    base_revision = serializers.IntegerField()


class WargameVersion(serializers.Serializer):
    number = serializers.IntegerField()
    saved = serializers.DateTimeField()
    author = serializers.CharField(allow_null=True)
    check_state = serializers.ChoiceField(choices=["unchecked", "passed", "failed"])
    check_result = serializers.DictField(allow_null=True)


class StaffWargame(serializers.Serializer):
    id = serializers.CharField()
    name = serializers.CharField(allow_blank=True)
    lead = serializers.CharField(allow_blank=True)
    about = serializers.CharField(allow_blank=True)
    site = serializers.CharField()
    revision = serializers.IntegerField()
    version = WargameVersion(allow_null=True)
    passed_version = serializers.IntegerField(allow_null=True)
    ready_ranges = serializers.IntegerField()


class WargamesQuery(serializers.Serializer):
    include_deleted = serializers.BooleanField(required=False, default=False)


class StaffWargameLine(StaffWargame):
    deleted = serializers.DateTimeField(allow_null=True)
    waf_files = serializers.ListField(child=serializers.CharField())


class CheckLine(serializers.Serializer):
    code = serializers.ChoiceField(choices=list(CHECK_CODES))
    subject = serializers.CharField(allow_blank=True)
    passed = serializers.BooleanField()
    detail = serializers.CharField(allow_blank=True, trim_whitespace=False)
    note = serializers.ChoiceField(choices=list(CHECK_NOTES), allow_blank=True)
    params = serializers.DictField()


class WargameCheck(serializers.Serializer):
    wargame = serializers.CharField()
    version = serializers.IntegerField()
    check_state = serializers.ChoiceField(choices=["unchecked", "passed", "failed"])
    state = serializers.ChoiceField(choices=list(CHECK_STATES), allow_null=True)
    allocation = serializers.IntegerField(allow_null=True)
    started = serializers.DateTimeField(allow_null=True)
    finished = serializers.DateTimeField(allow_null=True)
    lines = CheckLine(many=True)


class CheckStarted(serializers.Serializer):
    wargame = serializers.CharField(source="wargame_id")
    version = serializers.IntegerField(source="checked_version")
    allocation = serializers.IntegerField(source="pk")


class TryRange(serializers.Serializer):
    wargame = serializers.CharField()
    version = serializers.IntegerField()
    allocation = serializers.IntegerField()
    state = serializers.ChoiceField(choices=list(TRY_STATES))
    outdated = serializers.BooleanField()
    site = serializers.CharField()
    opened = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()
    closed = serializers.DateTimeField(allow_null=True)
    closed_reason = serializers.CharField(allow_blank=True)


class TryRequest(serializers.Serializer):
    kind = serializers.ChoiceField(choices=list(TRIED_KINDS))
    entry = serializers.DictField()


class TriedAlert(serializers.Serializer):
    engine = serializers.ChoiceField(choices=list(TRIED_ENGINES))
    signature = serializers.CharField(allow_blank=True, trim_whitespace=False)
    rule = serializers.CharField(allow_blank=True)
    count = serializers.IntegerField(min_value=1)


class TriedObjective(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()


class TryAnswer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=list(TRIED_KINDS))
    version = serializers.IntegerField()
    marker = serializers.CharField()
    status = serializers.IntegerField(allow_null=True)
    body = serializers.CharField(allow_blank=True, trim_whitespace=False)
    truncated = serializers.BooleanField()
    answered = serializers.BooleanField(allow_null=True)
    alerts = TriedAlert(many=True)
    alerts_waited_seconds = serializers.FloatField()
    lost = TriedObjective(many=True)
    already_lost = TriedObjective(many=True)
    judge_error = serializers.CharField(allow_blank=True)


class StoredWargame(StaffWargame):
    document = serializers.DictField(allow_null=True)


class LearnerWargame(serializers.Serializer):
    id = serializers.CharField()
    name = serializers.CharField()
    lead = serializers.CharField()
    about = serializers.CharField()
    host = serializers.CharField()
    customers = serializers.SerializerMethodField()

    def get_customers(self, wargame) -> bool:
        return bool(wargame.benign_requests)


class LearnerProblemSummary(serializers.Serializer):
    id = serializers.IntegerField()
    wargame = serializers.CharField(source="wargame_id")
    side = serializers.CharField()
    title = serializers.CharField()
    summary = serializers.CharField()
    matchups = serializers.SerializerMethodField()
    bot_steps = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_matchups(self, problem) -> list[str]:
        return matchups_of(problem) if getattr(problem, "setup", None) else []

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_bot_steps(self, problem) -> list[str]:
        setup = getattr(problem, "setup", None)
        return list(setup.bot_steps) if setup else []


class LearnerProblem(LearnerProblemSummary):
    body = serializers.CharField()
