from django.db import migrations


def clear_ending_of_ended_rounds(apps, schema_editor):
    apps.get_model("training", "Round").objects.filter(phase="ended").update(ending_since=None)


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0008_round_ending_since'),
    ]

    operations = [
        migrations.RunPython(clear_ending_of_ended_rounds, migrations.RunPython.noop),
    ]
