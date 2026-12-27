from django.db import migrations


def drop_missions_from_documents(apps, schema_editor):
    WargameVersion = apps.get_model("training", "WargameVersion")
    for version in WargameVersion.objects.filter(document__has_key="missions").only("pk", "document").iterator():
        document = {key: value for key, value in version.document.items() if key != "missions"}
        WargameVersion.objects.filter(pk=version.pk).update(document=document)


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0045_a_problem_is_played_from_either_side'),
    ]

    operations = [
        migrations.RunPython(drop_missions_from_documents, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='roundsetup',
            name='missions',
        ),
    ]
