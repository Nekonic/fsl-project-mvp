from django.db import migrations, models


def reload_seen_from_reloaded(apps, schema_editor):
    RuleSet = apps.get_model("training", "RuleSet")
    RuleSet.objects.update(reload_seen=models.F("reloaded"))


class Migration(migrations.Migration):

    dependencies = [
        ("training", "0032_mistake_per_version"),
    ]

    operations = [
        migrations.AddField(
            model_name="ruleset",
            name="reload_seen",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.RunPython(reload_seen_from_reloaded, migrations.RunPython.noop),
    ]
