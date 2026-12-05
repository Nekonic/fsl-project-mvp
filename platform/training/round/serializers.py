from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from training.models import ENDED_BY_ROLES, MATCHUPS, MISTAKE_KINDS, NOTE_KINDS, PHASES, PLAYER_SIDES, REASONS, RUN_STATES
from training.round import bot_runs, lifecycle

STATES = [("", ""), ("open", "open"), ("joinable", "joinable")]
MISSED_REASONS = [(why, why) for why in lifecycle.MISSED_REASONS]
RESPONSE_KINDS = [(kind, kind) for kind in lifecycle.RESPONSE_KINDS]
SPENT_BY = [(by, by) for by in lifecycle.SPENT_BY]
SERVER_STATE_CHOICES = [(state, state) for state in lifecycle.SERVER_STATES]
CORRELATIONS = [("marker", "marker"), ("window", "window")]


class OpenAllocation(serializers.Serializer):
    wargame = serializers.CharField(max_length=64)


class FreeRangeQuery(serializers.Serializer):
    wargame = serializers.CharField(max_length=64)


class FreeRange(serializers.Serializer):
    free = serializers.BooleanField()
    retry_after = serializers.IntegerField()


class PlayerLine(serializers.Serializer):
    side = serializers.ChoiceField(choices=PLAYER_SIDES)
    client = serializers.CharField()
    username = serializers.CharField(source="seated_username", allow_null=True, read_only=True, default=None)
    bot_name = serializers.CharField()
    step = serializers.CharField()
    bot_run = serializers.SerializerMethodField()
    left_of_round_s = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ChoiceField(choices=RUN_STATES, allow_null=True))
    def get_bot_run(self, player):
        run = bot_runs.latest_run(player)
        return run.status if run else None

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_left_of_round_s(self, player):
        run = bot_runs.latest_run(player)
        return bot_runs.left_of_round(run, player.round) if run else None


class RoundLine(serializers.Serializer):
    round = serializers.IntegerField(source="pk")
    wargame = serializers.CharField(source="allocation.wargame_id")
    problem = serializers.IntegerField(source="problem_id", allow_null=True)
    problem_title = serializers.CharField(source="problem.title", allow_null=True)
    matchup = serializers.CharField()
    phase = serializers.ChoiceField(choices=PHASES)
    ending = serializers.SerializerMethodField()
    starting_since = serializers.SerializerMethodField()
    players = PlayerLine(many=True, source="players.all")

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_starting_since(self, found) -> str | None:
        since = lifecycle.starting_since(found)
        return since.isoformat() if since else None

    @extend_schema_field(serializers.BooleanField())
    def get_ending(self, found) -> bool:
        return lifecycle.is_ending(found)


class AllocationShown(serializers.Serializer):
    allocation = serializers.IntegerField(source="pk")
    wargame = serializers.CharField(source="wargame_id")
    slot = serializers.IntegerField(allow_null=True)
    ready = serializers.BooleanField()
    objective_fallen = serializers.BooleanField()
    expires_at = serializers.DateTimeField()
    closed = serializers.DateTimeField(allow_null=True)
    ended_rounds = serializers.SerializerMethodField()
    rounds = RoundLine(many=True, source="rounds.all")

    @extend_schema_field(serializers.IntegerField())
    def get_ended_rounds(self, held) -> int:
        return held.rounds.filter(phase=lifecycle.ENDED).count()


class RangeObjective(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()


class AllocationDetail(AllocationShown):
    objectives = RangeObjective(many=True)


class Expiry(serializers.Serializer):
    expires_at = serializers.DateTimeField()


class Closed(serializers.Serializer):
    closed = serializers.DateTimeField()


class BotAsk(serializers.Serializer):
    name = serializers.CharField(max_length=64, required=False)
    step = serializers.CharField(max_length=16, required=False)

    def to_internal_value(self, data):
        unknown = sorted(set(data) - set(self.fields)) if isinstance(data, dict) else []
        if unknown:
            raise serializers.ValidationError({unknown[0]: "not a field of a bot seat"}, code="unknown_field")
        return super().to_internal_value(data)

    def validate(self, attrs):
        if len(attrs) != 1:
            raise serializers.ValidationError({"step": "one of step and name"}, code="invalid_choice")
        return attrs


class PlayerAsk(serializers.Serializer):
    username = serializers.CharField(max_length=150, required=False)
    bot = BotAsk(required=False)
    open = serializers.BooleanField(required=False)

    def validate(self, attrs):
        if len(attrs) != 1:
            raise serializers.ValidationError({"username": "one of username, bot and open"}, code="invalid_choice")
        return attrs


class PlayersAsk(serializers.Serializer):
    attack = PlayerAsk(required=False)
    defence = PlayerAsk(required=False)


class CreateRound(serializers.Serializer):
    problem = serializers.IntegerField(required=False, allow_null=True, default=None)
    matchup = serializers.ChoiceField(choices=MATCHUPS)
    players = PlayersAsk()


class Created(serializers.Serializer):
    round = serializers.IntegerField(source="round.pk")
    players = PlayerLine(many=True, source="round.players.all")
    bot_tokens = serializers.DictField(child=serializers.CharField())


class RoundsQuery(serializers.Serializer):
    mine = serializers.BooleanField(required=False, default=False)
    state = serializers.ChoiceField(choices=STATES, required=False, default="")


class Joined(serializers.Serializer):
    player = serializers.IntegerField(source="pk")
    side = serializers.ChoiceField(choices=PLAYER_SIDES)


class PhaseShown(serializers.Serializer):
    phase = serializers.ChoiceField(choices=PHASES)


class Ended(serializers.Serializer):
    ended = serializers.DateTimeField()
    reason = serializers.ChoiceField(choices=REASONS, source="end_reason")


class Forfeited(serializers.Serializer):
    ended = serializers.DateTimeField(allow_null=True)
    reason = serializers.ChoiceField(choices=REASONS, source="end_reason")


class RoundShown(serializers.Serializer):
    round = serializers.IntegerField(source="pk")
    allocation = serializers.IntegerField(source="allocation_id")
    wargame = serializers.CharField(source="allocation.wargame_id")
    problem = serializers.IntegerField(source="problem_id", allow_null=True)
    matchup = serializers.CharField()
    phase = serializers.ChoiceField(choices=PHASES)
    ending = serializers.SerializerMethodField()
    starting_since = serializers.SerializerMethodField()
    players = PlayerLine(many=True, source="players.all")
    started = serializers.DateTimeField(allow_null=True)
    ends_at = serializers.DateTimeField(allow_null=True)
    ended = serializers.DateTimeField(allow_null=True)
    end_reason = serializers.CharField()
    ended_by = serializers.CharField()
    ended_by_role = serializers.ChoiceField(choices=ENDED_BY_ROLES, allow_blank=True)
    operated = serializers.SerializerMethodField()
    judge_at = serializers.SerializerMethodField()

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_starting_since(self, found) -> str | None:
        since = lifecycle.starting_since(found)
        return since.isoformat() if since else None

    @extend_schema_field(serializers.BooleanField())
    def get_ending(self, found) -> bool:
        return lifecycle.is_ending(found)

    @extend_schema_field(serializers.DateTimeField(allow_null=True))
    def get_judge_at(self, found):
        return lifecycle.judge_at(found)

    @extend_schema_field(serializers.BooleanField())
    def get_operated(self, found) -> bool:
        return bool(self.context.get("operated", False))


class ScoreQuery(serializers.Serializer):
    correlation = serializers.ChoiceField(choices=CORRELATIONS, required=False)


class MissedResponse(serializers.Serializer):
    why = serializers.ChoiceField(choices=MISSED_REASONS)
    at = serializers.DateTimeField(allow_null=True)
    ip = serializers.CharField(allow_null=True)
    version = serializers.IntegerField(allow_null=True)
    by = serializers.ChoiceField(choices=SPENT_BY, allow_null=True, default=None)
    refused_attack = serializers.BooleanField(allow_null=True, default=None)
    attacks = serializers.IntegerField(allow_null=True, default=None)
    attacks_refused = serializers.IntegerField(allow_null=True, default=None)
    version_at = serializers.DateTimeField(allow_null=True, default=None)


class ResponseEarned(serializers.Serializer):
    kind = serializers.ChoiceField(choices=RESPONSE_KINDS)
    at = serializers.DateTimeField()
    ip = serializers.CharField(allow_null=True)
    by = serializers.ChoiceField(choices=SPENT_BY, allow_null=True)
    version = serializers.IntegerField(allow_null=True)
    version_at = serializers.DateTimeField(allow_null=True, default=None)


class LostObjective(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    difficulty = serializers.IntegerField(required=False)
    detected = serializers.BooleanField()
    responded = serializers.BooleanField()
    response_seconds = serializers.IntegerField(allow_null=True)
    attributed_marker = serializers.CharField(allow_null=True)
    penalty = serializers.BooleanField()
    window_actions = serializers.IntegerField(allow_null=True, default=None)
    detected_by = serializers.CharField(allow_null=True, default=None)
    detected_by_rule = serializers.CharField(allow_null=True, default=None)
    window_origins = serializers.ListField(child=serializers.CharField(), default=list)
    missed = MissedResponse(many=True, default=list)
    responded_by = ResponseEarned(allow_null=True, default=None)
    first_action_at = serializers.DateTimeField(allow_null=True, default=None)


class KeptObjective(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    difficulty = serializers.IntegerField(required=False)


class Objectives(serializers.Serializer):
    lost = LostObjective(many=True)
    kept = KeptObjective(many=True)
    weighted = serializers.FloatField(required=False)


class OriginActivity(serializers.Serializer):
    ip = serializers.CharField()
    actions = serializers.IntegerField()
    alerts = serializers.IntegerField()
    refused = serializers.IntegerField()
    cases = serializers.IntegerField(default=0)
    case_alerts = serializers.IntegerField(default=0)
    case_refused = serializers.IntegerField(default=0)
    requests = serializers.IntegerField(allow_null=True, default=None)
    all_alerts = serializers.SerializerMethodField()
    alerted_requests = serializers.IntegerField(allow_null=True, default=None)
    rule_refused = serializers.IntegerField(allow_null=True, default=None)
    denied = serializers.IntegerField(allow_null=True, default=None)
    limited = serializers.IntegerField(allow_null=True, default=None)
    spent_at = serializers.DateTimeField(allow_null=True, default=None)
    spent_by = serializers.CharField(allow_null=True, default=None)

    def get_all_alerts(self, origin) -> int:
        given = origin.get("all_alerts")
        return int(given) if given is not None else int(origin.get("alerts") or 0) + int(origin.get("case_alerts") or 0)


class FreeActions(serializers.Serializer):
    by_origin = OriginActivity(many=True)


class ScoredMistakeCase(serializers.Serializer):
    case = serializers.CharField()
    title = serializers.CharField()


class ScoredMistake(serializers.Serializer):
    kinds = serializers.ListField(child=serializers.ChoiceField(choices=MISTAKE_KINDS))
    engine = serializers.ChoiceField(choices=[("ids", "ids"), ("waf", "waf")])
    at = serializers.DateTimeField()
    cases = ScoredMistakeCase(many=True)
    addresses = serializers.ListField(child=serializers.CharField())


class Score(serializers.Serializer):
    pending = serializers.BooleanField()
    objectives = Objectives()
    free_actions = FreeActions()
    mistakes = ScoredMistake(many=True, required=False)
    mistakes_allowed = serializers.IntegerField(required=False)


class Topology(serializers.Serializer):
    zones = serializers.ListField(child=serializers.JSONField())
    nodes = serializers.ListField(child=serializers.JSONField())
    edges = serializers.ListField(child=serializers.JSONField())


class SiteQuery(serializers.Serializer):
    after = serializers.IntegerField(required=False, default=0, min_value=0)


class SiteRequest(serializers.Serializer):
    id = serializers.IntegerField()
    at = serializers.DateTimeField()
    method = serializers.CharField()
    url = serializers.CharField()
    status = serializers.IntegerField()
    size = serializers.IntegerField()


class Refill(serializers.Serializer):
    state = serializers.CharField()
    reason = serializers.CharField()


class SlotLine(serializers.Serializer):
    slot = serializers.IntegerField()
    wargame = serializers.CharField()
    allocation = serializers.IntegerField(allow_null=True)
    refill = Refill()


class Range(serializers.Serializer):
    slots = SlotLine(many=True)


class Removed(serializers.Serializer):
    kind = serializers.CharField()
    id = serializers.CharField()


class RemovedList(serializers.Serializer):
    removed = Removed(many=True)


class Fabric(serializers.Serializer):
    present = serializers.ListField(child=serializers.CharField())
    clean = serializers.BooleanField()
    created = serializers.ListField(child=serializers.CharField())


class Server(serializers.Serializer):
    host = serializers.CharField()
    server = serializers.CharField()
    status = serializers.CharField()
    state = serializers.ChoiceField(choices=SERVER_STATE_CHOICES)


class SlotStanding(serializers.Serializer):
    slot = serializers.IntegerField()
    wargame = serializers.CharField()
    servers = Server(many=True)
    blocked = serializers.ListField(child=serializers.CharField())
    failures = serializers.ListField(child=serializers.CharField())


class Pool(serializers.Serializer):
    slots = SlotStanding(many=True)


class ProbeAllocation(serializers.Serializer):
    allocation = serializers.IntegerField(source="pk")


class ProbeFailure(serializers.Serializer):
    case = serializers.CharField()
    code = serializers.CharField()


class ProbeProgress(serializers.Serializer):
    allocation = serializers.IntegerField()
    wargame = serializers.CharField()
    state = serializers.CharField()
    total = serializers.IntegerField()
    done = serializers.ListField(child=serializers.CharField())
    failed = ProbeFailure(many=True)


class PaceLine(serializers.Serializer):
    per_window = serializers.IntegerField()
    window_s = serializers.IntegerField()
    min_gap_s = serializers.IntegerField()


class AllowanceLine(serializers.Serializer):
    operations = serializers.ListField(child=serializers.CharField())
    cases = serializers.ListField(child=serializers.CharField())


class StepPlay(serializers.Serializer):
    model = serializers.CharField()
    family = serializers.CharField()
    pace = PaceLine()


class StepLine(serializers.Serializer):
    id = serializers.CharField()
    label = serializers.CharField()
    attack = StepPlay()
    defence = StepPlay()


class ClaimAsk(serializers.Serializer):
    restarted = serializers.BooleanField(required=False, default=False)
    launcher = serializers.DictField(required=False, default=dict)


class CardShown(serializers.Serializer):
    id = serializers.CharField()
    technique = serializers.CharField()
    name = serializers.CharField()
    quote = serializers.CharField()
    url = serializers.CharField()
    object_version = serializers.CharField()
    release = serializers.CharField()
    notice = serializers.CharField()


class StanceShown(CardShown):
    stance = serializers.CharField()


class PromptParts(serializers.Serializer):
    side = serializers.CharField()
    stance = serializers.CharField(allow_null=True)


class Claimed(serializers.Serializer):
    run = serializers.IntegerField()
    round = serializers.IntegerField()
    side = serializers.ChoiceField(choices=PLAYER_SIDES)
    step = serializers.CharField()
    token = serializers.CharField()
    model = serializers.CharField(source="play.model")
    budget_usd = serializers.FloatField(source="play.budget_usd")
    max_turns = serializers.IntegerField(source="play.max_turns")
    watch_s = serializers.IntegerField(source="play.watch_s", allow_null=True)
    pace = PaceLine(source="play.pace")
    allowance = AllowanceLine(source="play.allowance")
    card = StanceShown(allow_null=True)
    prompt = PromptParts()


class NoteAsk(serializers.Serializer):
    at = serializers.DateTimeField()
    kind = serializers.ChoiceField(choices=NOTE_KINDS)
    text = serializers.CharField(allow_blank=True, trim_whitespace=False)


class NotesAsk(serializers.Serializer):
    notes = NoteAsk(many=True)


class NotesKept(serializers.Serializer):
    kept = serializers.IntegerField()


class IntentLine(serializers.Serializer):
    row = serializers.CharField(max_length=32)
    text = serializers.CharField(max_length=500)


class FinishAsk(serializers.Serializer):
    exit = serializers.CharField(max_length=32)
    cost_usd = serializers.FloatField(required=False, allow_null=True, default=None)
    turns = serializers.IntegerField(required=False, allow_null=True, default=None, min_value=0)
    refusals = serializers.IntegerField(required=False, default=0, min_value=0)
    closing = serializers.CharField(required=False, default="", allow_blank=True, trim_whitespace=False)
    intents = IntentLine(many=True, required=False, default=list)


class RunShown(serializers.Serializer):
    run = serializers.IntegerField(source="pk")
    status = serializers.ChoiceField(choices=RUN_STATES)
    exit = serializers.CharField()


class Debrief(serializers.Serializer):
    round = serializers.IntegerField()
    matchup = serializers.CharField()
    pending = serializers.BooleanField()
    steps = serializers.DictField(child=serializers.CharField(allow_null=True))
    card = CardShown(allow_null=True)
    bots = serializers.ListField(child=serializers.JSONField())
    objectives = serializers.ListField(child=serializers.JSONField())
    timeline = serializers.ListField(child=serializers.JSONField())
    score = serializers.JSONField()


class RecordsQuery(serializers.Serializer):
    problem = serializers.IntegerField(required=False)
    limit = serializers.IntegerField(required=False, min_value=1, max_value=200)
    offset = serializers.IntegerField(required=False, min_value=0)


class RecordLine(serializers.Serializer):
    record = serializers.IntegerField(source="pk")
    round_number = serializers.IntegerField()
    wargame = serializers.CharField(source="wargame_id", allow_null=True)
    problem = serializers.IntegerField(source="problem_id", allow_null=True)
    problem_title = serializers.CharField(source="problem.title", allow_null=True)
    matchup = serializers.CharField()
    attack_player = serializers.CharField(allow_null=True, default=None)
    defence_player = serializers.CharField(allow_null=True, default=None)
    steps = serializers.DictField(child=serializers.CharField())
    started = serializers.DateTimeField(allow_null=True)
    ended = serializers.DateTimeField(allow_null=True)
    end_reason = serializers.CharField()
    ended_by = serializers.CharField()
    ended_by_role = serializers.ChoiceField(choices=ENDED_BY_ROLES, allow_blank=True)
    incomplete = serializers.BooleanField()


class RecordShown(RecordLine):
    card = serializers.CharField()
    score = serializers.JSONField(allow_null=True)
    debrief = serializers.JSONField()
    bot = serializers.JSONField()


class RecordedFile(serializers.Serializer):
    name = serializers.CharField()
    content = serializers.CharField()


class ProbeRecordings(serializers.Serializer):
    files = RecordedFile(many=True)
