from django.db import migrations, models


def settings_from_postures(apps, schema_editor):
    model = lambda name: apps.get_model("training", name).objects
    postures = {posture.pk: posture for posture in model("Posture").all()}
    of_round = dict(model("RoundSetup").exclude(posture=None).values_list("problem_id", "posture_id"))
    for problem_id, own in model("Problem").values_list("pk", "start_posture_id"):
        held = postures.get(of_round.get(problem_id) or own)
        if held is not None:
            model("Problem").filter(pk=problem_id).update(
                settings={"suricata_rules": held.suricata_rules, "waf_files": held.waf_files})


def postures_from_settings(apps, schema_editor):
    model = lambda name: apps.get_model("training", name).objects
    for problem in model("Problem").exclude(settings=None):
        made = model("Posture").create(wargame_id=problem.wargame_id, name=f"problem {problem.pk}", **problem.settings)
        model("Problem").filter(pk=problem.pk).update(start_posture=made)


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0038_kept_scores_in_the_current_shape'),
    ]

    operations = [
        migrations.AddField(
            model_name='problem',
            name='settings',
            field=models.JSONField(blank=True, default=None, null=True),
        ),
        migrations.RunPython(settings_from_postures, postures_from_settings),
        migrations.RemoveField(
            model_name='problem',
            name='start_posture',
        ),
        migrations.RenameField(
            model_name='problem',
            old_name='settings',
            new_name='start_posture',
        ),
        migrations.RemoveField(
            model_name='roundsetup',
            name='posture',
        ),
        migrations.DeleteModel(
            name='Posture',
        ),
    ]
