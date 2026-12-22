from datetime import UTC, datetime

from django.conf import settings
from django.db import models

from cr.config import check_range
from domain.round_rules import (BOT, CUSTOMER_DENIED, CUSTOMER_REFUSED, END_REASONS, HUMAN, REPLAY_REFUSED, Matchup,
                                Phase)
from domain.scoring.fall import TIMED_BY as FALL_TIMINGS
from domain.types import ACTION_KINDS, CORRELATION_STRATEGIES, ENGINES

PROBLEM_SIDES = [("attack", "attack"), ("defence", "defence"), ("both", "both")]


def kept_unless(still_held, collector, field, sub_objs, using) -> None:
    held = list(still_held(sub_objs)[:20])
    if held:
        raise models.ProtectedError(f"{field.model.__name__}.{field.name} is still in play", set(held))
    models.SET_NULL(collector, field, sub_objs, using)


def null_once_round_ended(collector, field, sub_objs, using) -> None:
    kept_unless(lambda seats: seats.exclude(round__phase=Phase.ENDED.value), collector, field, sub_objs, using)


def null_once_closed(collector, field, sub_objs, using) -> None:
    kept_unless(lambda allocations: allocations.filter(closed=None), collector, field, sub_objs, using)


class Wargame(models.Model):
    id = models.CharField(max_length=32, primary_key=True)
    name = models.CharField(max_length=200, blank=True, default="")
    lead = models.CharField(max_length=200, blank=True, default="")
    about = models.TextField(blank=True, default="")
    revision = models.PositiveIntegerField(default=1)
    deleted = models.DateTimeField(null=True, blank=True)
    ready_ranges = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["id"]


CHECK_STATES = [(state, state) for state in ("unchecked", "passed", "failed")]


class WargameVersion(models.Model):
    wargame = models.ForeignKey(Wargame, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    document = models.JSONField()
    saved = models.DateTimeField(auto_now_add=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="+")
    author_name = models.CharField(max_length=150, blank=True, default="")
    check_state = models.CharField(max_length=10, choices=CHECK_STATES, default="unchecked")
    check_result = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["wargame_id", "number"]
        constraints = [models.UniqueConstraint(fields=["wargame", "number"], name="one_version_number_per_wargame")]


class Posture(models.Model):
    wargame = models.ForeignKey(Wargame, on_delete=models.PROTECT, related_name="postures")
    name = models.CharField(max_length=100)
    suricata_rules = models.TextField(blank=True, default="")
    waf_files = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["wargame_id", "name"]
        constraints = [models.UniqueConstraint(fields=["wargame", "name"], name="one_posture_name_per_wargame")]


class Problem(models.Model):
    wargame = models.ForeignKey(Wargame, on_delete=models.PROTECT, related_name="problems")
    side = models.CharField(max_length=8, choices=PROBLEM_SIDES)
    title = models.CharField(max_length=200)
    summary = models.TextField(blank=True, default="")
    body = models.TextField(blank=True, default="")
    published = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=1)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="+")
    author_name = models.CharField(max_length=150, blank=True, default="")
    updated = models.DateTimeField(auto_now=True)
    start_posture = models.ForeignKey(Posture, on_delete=models.PROTECT, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["id"]


class RoundSetup(models.Model):
    problem = models.OneToOneField(Problem, on_delete=models.CASCADE, related_name="setup")
    posture = models.ForeignKey(Posture, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    time_limit_s = models.PositiveIntegerField(null=True, blank=True)
    bot_steps = models.JSONField(default=list)
    missions = models.JSONField(null=True, blank=True, default=None)


PURPOSES = [(purpose, purpose) for purpose in ("round", "check", "try")]
MATCHUPS = [(matchup.value, matchup.value) for matchup in Matchup]
PHASES = [(phase.value, phase.value) for phase in Phase]
START_SETTLED = frozenset({Phase.RUNNING.value, Phase.ENDED.value})
PLAYER_SIDES = [(side, side) for side in ("attack", "defence")]
CLIENTS = [(client, client) for client in (HUMAN, BOT)]
REASONS = [(reason, reason) for reason in END_REASONS]
ENDED_BY_ROLES = [(role, role) for role in ("opener", "staff")]
TIMED_BY = [(rule, rule) for rule in FALL_TIMINGS]


class Allocation(models.Model):
    wargame = models.ForeignKey(Wargame, on_delete=models.PROTECT, related_name="+")
    purpose = models.CharField(max_length=8, choices=PURPOSES)
    slot = models.PositiveIntegerField(null=True, blank=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=null_once_closed, null=True, blank=True,
                                  related_name="+")
    opened = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    closed = models.DateTimeField(null=True, blank=True)
    closed_reason = models.CharField(max_length=24, blank=True, default="")
    browse_marker = models.CharField(max_length=64, blank=True, default="")
    checked_version = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["id"]

    @property
    def range_wargame(self) -> str:
        return check_range(self.wargame_id, self.checked_version) if self.checked_version else self.wargame_id


class Round(models.Model):
    allocation = models.ForeignKey(Allocation, on_delete=models.CASCADE, related_name="rounds")
    problem = models.ForeignKey(Problem, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    matchup = models.CharField(max_length=16, choices=MATCHUPS, blank=True, default="")
    phase = models.CharField(max_length=8, choices=PHASES, default=Phase.CREATED.value)
    snapshot = models.JSONField(default=dict)
    baseline = models.JSONField(null=True, blank=True)
    traffic = models.JSONField(default=dict)
    started = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    ended = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=24, choices=REASONS, blank=True, default="")
    ended_by = models.CharField(max_length=150, blank=True, default="")
    ended_by_role = models.CharField(max_length=8, choices=ENDED_BY_ROLES, blank=True, default="")
    reading_since = models.DateTimeField(null=True, blank=True)
    ending_since = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    judged_at = models.DateTimeField(null=True, blank=True)
    unavailable_reads = models.JSONField(default=dict)

    class Meta:
        ordering = ["id"]

    @property
    def counts_play(self) -> bool:
        return self.phase == Phase.RUNNING.value or (self.phase == Phase.ENDED.value and self.ending_since is not None)

    @property
    def own_logs_from(self) -> datetime:
        if self.started:
            return self.started
        earlier = (Round.objects.filter(allocation_id=self.allocation_id, ended__isnull=False).exclude(pk=self.pk)
                   .aggregate(latest=models.Max("ended"))["latest"])
        return max(self.allocation.opened, earlier) if earlier else self.allocation.opened


class Player(models.Model):
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="players")
    side = models.CharField(max_length=8, choices=PLAYER_SIDES)
    client = models.CharField(max_length=8, choices=CLIENTS)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=null_once_round_ended, null=True, blank=True,
                             related_name="+")
    username = models.CharField(max_length=150, blank=True, default="")
    bot_name = models.CharField(max_length=64, blank=True, default="")
    token_hash = models.CharField(max_length=64, null=True, blank=True, unique=True)
    token_revoked_at = models.DateTimeField(null=True, blank=True)
    step = models.CharField(max_length=16, blank=True, default="")

    class Meta:
        ordering = ["round_id", "side"]
        constraints = [models.UniqueConstraint(fields=["round", "side"], name="one_player_per_side")]

    @property
    def seated_username(self) -> str | None:
        return self.user.username if self.user_id else (self.username or None)


RUN_STATES = [(state, state) for state in ("queued", "running", "finished", "failed")]
NOTE_KINDS = [(kind, kind) for kind in ("text", "call", "denied", "refused", "result", "error")]


class BotRun(models.Model):
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="bot_runs")
    status = models.CharField(max_length=8, choices=RUN_STATES, default="queued")
    model = models.CharField(max_length=64)
    queued = models.DateTimeField(auto_now_add=True)
    claimed = models.DateTimeField(null=True, blank=True)
    finished = models.DateTimeField(null=True, blank=True)
    exit = models.CharField(max_length=32, blank=True, default="")
    cost_usd = models.FloatField(null=True, blank=True)
    turns = models.PositiveIntegerField(null=True, blank=True)
    refusals = models.PositiveIntegerField(default=0)
    closing = models.TextField(blank=True, default="")
    intents = models.JSONField(default=list)
    launcher = models.JSONField(default=dict)

    class Meta:
        ordering = ["id"]


class BotNote(models.Model):
    run = models.ForeignKey(BotRun, on_delete=models.CASCADE, related_name="notes")
    at = models.DateTimeField()
    kind = models.CharField(max_length=8, choices=NOTE_KINDS)
    text = models.TextField()

    class Meta:
        ordering = ["at", "id"]


class RoundRecord(models.Model):
    round_number = models.PositiveIntegerField(unique=True)
    wargame = models.ForeignKey(Wargame, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    problem = models.ForeignKey(Problem, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    matchup = models.CharField(max_length=16, choices=MATCHUPS)
    attack_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+")
    defence_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="+")
    attack_username = models.CharField(max_length=150, blank=True, default="")
    defence_username = models.CharField(max_length=150, blank=True, default="")
    steps = models.JSONField(default=dict)
    started = models.DateTimeField(null=True, blank=True)
    ended = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=24, choices=REASONS, blank=True, default="")
    ended_by = models.CharField(max_length=150, blank=True, default="")
    ended_by_role = models.CharField(max_length=8, choices=ENDED_BY_ROLES, blank=True, default="")
    score = models.JSONField(null=True, blank=True)
    debrief = models.JSONField(default=dict)
    bot = models.JSONField(default=dict)
    incomplete = models.BooleanField(default=False)
    kept = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-round_number"]

    @property
    def attack_player(self) -> str | None:
        return self.attack_user.username if self.attack_user_id else (self.attack_username or None)

    @property
    def defence_player(self) -> str | None:
        return self.defence_user.username if self.defence_user_id else (self.defence_username or None)


class CustomerRequest(models.Model):
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="customer_requests")
    marker = models.CharField(max_length=64)
    action = models.CharField(max_length=100)
    user = models.CharField(max_length=32)
    origin = models.CharField(max_length=32)
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    method = models.CharField(max_length=8)
    path = models.TextField()
    status = models.PositiveSmallIntegerField()
    sent_at = models.DateTimeField()
    elapsed_ms = models.PositiveIntegerField(default=0)
    benign_case = models.CharField(max_length=100, null=True, blank=True)

    class Meta:
        ordering = ["sent_at"]
        constraints = [models.UniqueConstraint(fields=["round", "marker"], name="one_customer_request_per_marker")]


ACTION_KIND_CHOICES = [(kind, kind) for kind in ACTION_KINDS]
CORRELATIONS = [(strategy, strategy) for strategy in CORRELATION_STRATEGIES]
STOPPED_BY = [(reason, reason) for reason in ("player", "origin_spent", "round_end")]


class Action(models.Model):
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="actions")
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="actions")
    kind = models.CharField(max_length=8, choices=ACTION_KIND_CHOICES)
    case_id = models.CharField(max_length=100, null=True, blank=True)
    malicious = models.BooleanField(null=True, blank=True)
    expect = models.CharField(max_length=200, null=True, blank=True)
    marker = models.CharField(max_length=64)
    correlation = models.CharField(max_length=8, choices=CORRELATIONS)
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    started = models.DateTimeField()
    ended = models.DateTimeField()
    meta = models.JSONField(default=dict)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["round", "marker"], name="one_action_per_marker")]


class ToolRun(models.Model):
    action = models.OneToOneField(Action, on_delete=models.CASCADE, related_name="run")
    tool = models.CharField(max_length=32)
    argv = models.JSONField(default=list)
    started = models.DateTimeField()
    ended = models.DateTimeField(null=True, blank=True)
    exit_code = models.IntegerField(null=True, blank=True)
    stopped_by = models.CharField(max_length=16, choices=STOPPED_BY, null=True, blank=True)
    output_path = models.CharField(max_length=200)

    class Meta:
        ordering = ["id"]


SPENT_BY = [(reason, reason) for reason in ("deny", "limit_req", "player")]


class Origin(models.Model):
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="origins")
    origin_id = models.CharField(max_length=32)
    ip = models.GenericIPAddressField()
    label = models.CharField(max_length=100)
    spent_at = models.DateTimeField(null=True, blank=True)
    spent_by = models.CharField(max_length=16, choices=SPENT_BY, blank=True, default="")
    left_at = models.DateTimeField(null=True, blank=True)
    worn_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["round", "ip"], name="one_row_per_origin")]


ENGINE_CHOICES = [(engine, engine) for engine in ENGINES]
RULE_SOURCES = [("setup", "setup"), ("console", "console"), ("terminal", "terminal")]


class RuleTest(models.Model):
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="rule_tests")
    player = models.ForeignKey(Player, on_delete=models.CASCADE, null=True, blank=True, related_name="rule_tests")
    engine = models.CharField(max_length=8, choices=ENGINE_CHOICES)
    sha = models.CharField(max_length=64)
    files = models.JSONField(default=dict)
    syntax_ok = models.BooleanField(default=False)
    result = models.JSONField(default=dict)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]


class RuleSet(models.Model):
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="rule_sets")
    engine = models.CharField(max_length=8, choices=ENGINE_CHOICES)
    version = models.PositiveIntegerField()
    files = models.JSONField(default=dict)
    sha = models.CharField(max_length=64)
    source = models.CharField(max_length=8, choices=RULE_SOURCES, default="console")
    applied_at = models.DateTimeField()
    tested = models.ForeignKey(RuleTest, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    same_as_tested = models.BooleanField(default=False)
    sensors = models.JSONField(default=list)
    reloaded = models.FloatField(null=True, blank=True)
    reload_seen = models.FloatField(null=True, blank=True)

    @property
    def took_effect(self) -> datetime:
        if self.reloaded is None:
            return self.applied_at
        return min(self.applied_at, datetime.fromtimestamp(self.reloaded, UTC))

    @property
    def in_round_from(self) -> datetime:
        started = self.round.started
        return max(self.took_effect, started) if started else self.took_effect

    @property
    def shown_from(self) -> datetime | None:
        return self.in_round_from if self.round.phase in START_SETTLED else None

    class Meta:
        ordering = ["round_id", "engine", "version"]
        constraints = [models.UniqueConstraint(fields=["round", "engine", "version"], name="one_rule_set_per_version")]


MISTAKE_KINDS = [(kind, kind) for kind in (CUSTOMER_REFUSED, CUSTOMER_DENIED, REPLAY_REFUSED)]


class Mistake(models.Model):
    round = models.ForeignKey(Round, on_delete=models.CASCADE, related_name="mistakes")
    side = models.CharField(max_length=8, choices=PLAYER_SIDES)
    kind = models.CharField(max_length=16, choices=MISTAKE_KINDS)
    engine = models.CharField(max_length=8, choices=ENGINE_CHOICES)
    version = models.PositiveIntegerField()
    sha = models.CharField(max_length=64)
    addresses = models.JSONField(default=list)
    cases = models.JSONField(default=list)
    at = models.DateTimeField()

    class Meta:
        ordering = ["round_id", "at", "id"]
        constraints = [models.UniqueConstraint(fields=["round", "side", "engine", "version"],
                                               name="one_mistake_per_version")]
