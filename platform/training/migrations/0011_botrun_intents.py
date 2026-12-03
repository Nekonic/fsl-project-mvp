from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("training", "0010_round_ended_by"),
    ]

    operations = [
        migrations.AddField(
            model_name="botrun",
            name="intents",
            field=models.JSONField(default=list),
        ),
    ]
