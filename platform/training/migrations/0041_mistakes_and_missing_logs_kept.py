from django.db import migrations, models

MISTAKES_ALLOWED = 3
KIND_NOW = {"benign_refused": "replay_refused"}


def mistake_of(event):
    kinds = {KIND_NOW.get(kind, kind) for kind in event.get("mistakes") or [event["mistake"]]}
    return {"kinds": sorted(kinds), "engine": event["engine"], "at": event["at"], "addresses": [], "requests": []}


def mistakes_from_the_kept_log(apps, schema_editor):
    RoundRecord = apps.get_model("training", "RoundRecord")
    for record in RoundRecord.objects.filter(score__isnull=False).only("pk", "score", "debrief").iterator():
        if "timeline" in record.debrief:
            mistakes = [mistake_of(event) for event in record.debrief["timeline"] if event["kind"] == "defence.mistake"]
            RoundRecord.objects.filter(pk=record.pk).update(
                score={**record.score, "mistakes": mistakes, "mistakes_allowed": MISTAKES_ALLOWED})


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0040_problem_holds_its_settings'),
    ]

    operations = [
        migrations.AddField(
            model_name='round',
            name='judged_without_logs',
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.RunPython(mistakes_from_the_kept_log, migrations.RunPython.noop),
    ]
