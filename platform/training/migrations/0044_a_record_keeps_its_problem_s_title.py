from django.db import migrations, models


def titles_from_the_problems_and_the_kept_rounds(apps, schema_editor):
    RoundRecord, Round = (apps.get_model("training", name) for name in ("RoundRecord", "Round"))
    for record in RoundRecord.objects.select_related("problem").only("pk", "round_number", "problem__title").iterator():
        snapshot = {} if record.problem else (Round.objects.filter(pk=record.round_number)
                                              .values_list("snapshot", flat=True).first() or {})
        title = record.problem.title if record.problem else (snapshot.get("problem") or {}).get("title", "")
        if title:
            RoundRecord.objects.filter(pk=record.pk).update(kept_title=title)


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0043_a_wargame_s_first_problem_is_settled_once'),
    ]

    operations = [
        migrations.AddField(
            model_name='roundrecord',
            name='kept_title',
            field=models.CharField(blank=True, db_default='', default='', max_length=200),
        ),
        migrations.RunPython(titles_from_the_problems_and_the_kept_rounds, migrations.RunPython.noop),
    ]
