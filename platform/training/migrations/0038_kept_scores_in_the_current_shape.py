import json
from math import ceil

from django.db import migrations

SCORE_PARTS = ("objectives", "free_actions")
OBJECTIVE_PARTS = ("lost", "kept")
LOST_KEYS = ("key", "name", "detected", "responded", "response_seconds", "attributed_marker", "penalty",
             "window_actions", "detected_by", "detected_by_rule", "window_origins", "responded_by",
             "first_action_at", "fell_at", "submitted_at", "timed_by")
KEPT_KEYS = ("key", "name")
SHORTEST_RESPONSE_SECONDS = 1


def lost_now(lost):
    if not isinstance(lost, dict):
        return lost
    now = {name: value for name, value in lost.items() if name in LOST_KEYS}
    seconds = now.get("response_seconds")
    if isinstance(seconds, float):
        now["response_seconds"] = max(SHORTEST_RESPONSE_SECONDS, ceil(seconds))
    return {**now, "penalty": now.get("penalty", False)}


def kept_now(kept):
    return {name: value for name, value in kept.items() if name in KEPT_KEYS} if isinstance(kept, dict) else kept


def origin_now(origin):
    if not isinstance(origin, dict) or "all_alerts" in origin:
        return origin
    counted = (origin.get("alerts"), origin.get("case_alerts", 0))
    if not all(isinstance(count, int) for count in counted):
        return origin
    return {**origin, "all_alerts": sum(counted)}


def each(rows, shaped):
    return [shaped(row) for row in rows] if isinstance(rows, list) else rows


def in_the_current_shape(score):
    if not isinstance(score, dict):
        return score
    now = {part: value for part, value in score.items() if part in SCORE_PARTS}
    objectives = now.get("objectives")
    if isinstance(objectives, dict):
        now["objectives"] = {part: each(rows, lost_now if part == "lost" else kept_now)
                             for part, rows in objectives.items() if part in OBJECTIVE_PARTS}
    free = now.get("free_actions")
    if isinstance(free, dict) and "by_origin" in free:
        now["free_actions"] = {**free, "by_origin": each(free["by_origin"], origin_now)}
    return now


def same(kept, now):
    return json.dumps(kept, sort_keys=True) == json.dumps(now, sort_keys=True)


def kept_scores_in_the_current_shape(apps, schema_editor):
    RoundRecord = apps.get_model("training", "RoundRecord")
    for record in RoundRecord.objects.only("pk", "score", "debrief").iterator():
        changed = {}
        score = in_the_current_shape(record.score)
        if not same(record.score, score):
            changed["score"] = score
        if isinstance(record.debrief, dict) and "score" in record.debrief:
            debrief = {**record.debrief, "score": in_the_current_shape(record.debrief["score"])}
            if not same(record.debrief, debrief):
                changed["debrief"] = debrief
        if changed:
            RoundRecord.objects.filter(pk=record.pk).update(**changed)


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0037_ready_ranges_default_one'),
    ]

    operations = [
        migrations.RunPython(kept_scores_in_the_current_shape, migrations.RunPython.noop),
    ]
