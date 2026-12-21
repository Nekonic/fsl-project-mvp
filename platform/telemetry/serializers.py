from rest_framework import serializers

from telemetry.events import KINDS
from telemetry.models import ENGINE_CHOICES

EVENT_KINDS = [(kind, kind) for kind in sorted(KINDS)]


class Cursor(serializers.Serializer):
    after = serializers.IntegerField(min_value=0, default=0)
    kinds = serializers.CharField(required=False, max_length=1000)
    tail = serializers.BooleanField(required=False, default=False)

    def validate_kinds(self, value):
        asked = frozenset(part for part in value.split(",") if part)
        unknown = sorted(asked - frozenset(KINDS))
        if unknown:
            raise serializers.ValidationError(f"unknown event kinds: {', '.join(unknown)}", code="invalid")
        return asked


class StreamCursor(serializers.Serializer):
    after = serializers.IntegerField(min_value=0, default=0)
    tail = serializers.BooleanField(required=False, default=False)


def last_event_id(given: str | None) -> int | None:
    return int(given) if given and given.isdigit() else None


class Event(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=EVENT_KINDS)
    at = serializers.DateTimeField()
    player_side = serializers.ChoiceField(choices=["attack", "defence"], allow_null=True)
    body = serializers.DictField()


class Page(serializers.Serializer):
    events = Event(many=True)
    next = serializers.IntegerField()
    more = serializers.BooleanField(default=False)
    judged = serializers.BooleanField(default=False)


class AlertQuery(serializers.Serializer):
    after = serializers.IntegerField(min_value=0, default=0)
    before = serializers.IntegerField(min_value=0, required=False)
    engine = serializers.ChoiceField(choices=ENGINE_CHOICES, required=False)
    rule = serializers.CharField(required=False, max_length=64)
    src = serializers.IPAddressField(required=False)


class TrafficQuery(serializers.Serializer):
    after = serializers.CharField(required=False, default="", allow_blank=True, max_length=4096)


class Alert(serializers.Serializer):
    id = serializers.IntegerField(source="pk")
    time = serializers.DateTimeField(source="timestamp")
    engine = serializers.CharField()
    rule = serializers.CharField()
    signature = serializers.CharField()
    src_ip = serializers.CharField(allow_null=True)
    request_id = serializers.CharField(source="marker", allow_null=True)
    uri = serializers.CharField()
    blocked = serializers.BooleanField()


class Alerts(serializers.Serializer):
    alerts = Alert(many=True)
    next = serializers.IntegerField()
    more = serializers.BooleanField()
    total = serializers.IntegerField()


class TrafficOrigin(serializers.Serializer):
    ip = serializers.CharField()
    requests = serializers.IntegerField()
    refused = serializers.IntegerField()
    last_at = serializers.DateTimeField(allow_null=True)
    spent_by = serializers.CharField(allow_blank=True)


class Traffic(serializers.Serializer):
    by_origin = TrafficOrigin(many=True)
    next = serializers.CharField()
    settle_seconds = serializers.FloatField()
