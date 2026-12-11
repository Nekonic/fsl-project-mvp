from datetime import UTC, datetime

from django.db import migrations, models


def took_effect(rule_set):
    if rule_set.reloaded is None:
        return rule_set.applied_at
    return min(rule_set.applied_at, datetime.fromtimestamp(rule_set.reloaded, UTC))


def version_live_at(versions, at):
    live = None
    for rule_set in versions:
        if took_effect(rule_set) <= at:
            live = rule_set
    return live


def mistakes_named_by_version(apps, schema_editor):
    Mistake = apps.get_model("training", "Mistake")
    RuleSet = apps.get_model("training", "RuleSet")
    for made in Mistake.objects.all().iterator():
        versions = list(RuleSet.objects.filter(round_id=made.round_id, engine=made.engine).order_by("version"))
        live = version_live_at(versions, made.at)
        if live is None or live.sha != made.sha:
            live = next((one for one in versions if one.sha == made.sha), live)
        Mistake.objects.filter(pk=made.pk).update(version=live.version if live else 0)


class Migration(migrations.Migration):

    dependencies = [
        ("training", "0031_allocation_tries"),
    ]

    operations = [
        migrations.AddField(
            model_name="mistake",
            name="version",
            field=models.PositiveIntegerField(default=0),
            preserve_default=False,
        ),
        migrations.RunPython(mistakes_named_by_version, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name="mistake",
            name="one_mistake_per_change",
        ),
        migrations.AddConstraint(
            model_name="mistake",
            constraint=models.UniqueConstraint(fields=("round", "side", "engine", "version"),
                                               name="one_mistake_per_version"),
        ),
    ]
