from django.db import migrations, models
from django.utils import timezone


def wear_the_first_not_left(apps, schema_editor):
    Origin = apps.get_model("training", "Origin")
    now = timezone.now()
    for round_id in Origin.objects.values_list("round_id", flat=True).distinct():
        worn = Origin.objects.filter(round_id=round_id, left_at=None).order_by("id").first()
        if worn is not None:
            Origin.objects.filter(pk=worn.pk).update(worn_at=now)


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0019_origin_left_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='origin',
            name='worn_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(wear_the_first_not_left, migrations.RunPython.noop),
    ]
