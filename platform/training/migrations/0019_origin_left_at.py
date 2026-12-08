from django.db import migrations, models
from django.db.models import F


def left_when_spent(apps, schema_editor):
    apps.get_model("training", "Origin").objects.exclude(spent_at=None).update(left_at=F("spent_at"))


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0018_round_setup_missions'),
    ]

    operations = [
        migrations.AddField(
            model_name='origin',
            name='left_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(left_when_spent, migrations.RunPython.noop),
    ]
