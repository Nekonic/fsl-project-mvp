from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from training.content import bot_catalog
from training.models import PROBLEM_SIDES

MATCHUPS = ["def_vs_bot", "atk_vs_bot"]


class MissionStep(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    check = serializers.CharField()


class RoundSetup(serializers.Serializer):
    matchups = serializers.ListField(child=serializers.ChoiceField(choices=MATCHUPS))
    posture = serializers.CharField(allow_null=True, required=False)
    probe_cases = serializers.ListField(child=serializers.CharField(), default=list)
    objectives = serializers.ListField(child=serializers.CharField(), default=list)
    traffic = serializers.CharField(allow_null=True, required=False)
    benign_every_s = serializers.IntegerField(required=False)
    time_limit_s = serializers.IntegerField(allow_null=True, required=False)
    bot_steps = serializers.ListField(child=serializers.CharField(), required=False)
    cards = serializers.ListField(child=serializers.CharField(), required=False)
    missions = MissionStep(many=True, allow_null=True, required=False)


class InlinePosture(serializers.Serializer):
    name = serializers.CharField()
    suricata_rules = serializers.CharField(allow_blank=True, default="")
    waf_files = serializers.DictField(child=serializers.CharField(allow_blank=True, trim_whitespace=False))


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


class Validation(serializers.Serializer):
    ok = serializers.BooleanField()
    errors = serializers.ListField(child=serializers.DictField())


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


class ObjectiveName(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    category = serializers.CharField()
    difficulty = serializers.IntegerField()


class CaseLine(serializers.Serializer):
    name = serializers.CharField()
    title = serializers.CharField()
    malicious = serializers.BooleanField()
    tool_case = serializers.BooleanField()
    recorded = serializers.BooleanField()
    expect = serializers.CharField(allow_null=True)


class CardLine(serializers.Serializer):
    id = serializers.CharField()
    technique = serializers.CharField()
    name = serializers.CharField()


class ProbeCaseChoice(serializers.Serializer):
    name = serializers.CharField()
    title = serializers.CharField()


class RecordedProbes(serializers.Serializer):
    recorded_at = serializers.DateTimeField()
    recorded = serializers.IntegerField()
    total = serializers.IntegerField()


class Wargame(serializers.Serializer):
    id = serializers.CharField()
    app = serializers.CharField()
    title = serializers.CharField()
    image = serializers.CharField()
    public_url = serializers.CharField()
    hosts = serializers.ListField(child=serializers.CharField())
    objective_model = serializers.CharField()
    case_file = serializers.CharField()
    default_traffic = serializers.CharField(allow_null=True)
    waf_files = serializers.SerializerMethodField()
    cards = serializers.SerializerMethodField()
    objectives = serializers.SerializerMethodField()
    probe_cases = serializers.SerializerMethodField()
    cases = serializers.SerializerMethodField()
    probes = serializers.SerializerMethodField()
    missions = serializers.SerializerMethodField()

    @extend_schema_field(MissionStep(many=True))
    def get_missions(self, wargame) -> list[dict]:
        return [dict(step) for step in wargame.missions]

    @extend_schema_field(CaseLine(many=True))
    def get_cases(self, wargame) -> list[dict]:
        return self.context["cases_of"](wargame.id)

    @extend_schema_field(RecordedProbes(allow_null=True))
    def get_probes(self, wargame) -> dict | None:
        return self.context["probes_of"](wargame.id)

    @extend_schema_field(ProbeCaseChoice(many=True))
    def get_probe_cases(self, wargame) -> list[dict]:
        return self.context["probe_cases"](wargame.id)

    @extend_schema_field(ObjectiveName(many=True))
    def get_objectives(self, wargame) -> list[dict]:
        return self.context["objective_names"](wargame.id)

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_waf_files(self, wargame) -> list[str]:
        return list(self.context.get("waf_files", ()))

    @extend_schema_field(CardLine(many=True))
    def get_cards(self, wargame) -> list[dict]:
        return [{"id": card.id, "technique": card.technique, "name": card.name}
                for card in bot_catalog.cards() if wargame.app in card.apps]


class LearnerWargame(serializers.Serializer):
    id = serializers.CharField()
    title = serializers.CharField()
    host = serializers.CharField()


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
        setup = getattr(problem, "setup", None)
        return list(setup.matchups) if setup else []

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_bot_steps(self, problem) -> list[str]:
        setup = getattr(problem, "setup", None)
        return list(setup.bot_steps) if setup else []


class LearnerProblem(LearnerProblemSummary):
    body = serializers.CharField()
