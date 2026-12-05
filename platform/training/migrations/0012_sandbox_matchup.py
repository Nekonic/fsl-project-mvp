from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0011_botrun_intents'),
    ]

    operations = [
        migrations.AlterField(
            model_name='round',
            name='matchup',
            field=models.CharField(blank=True, choices=[('pvp', 'pvp'), ('def_vs_bot', 'def_vs_bot'), ('atk_vs_bot', 'atk_vs_bot'), ('sandbox', 'sandbox')], default='', max_length=16),
        ),
        migrations.AlterField(
            model_name='roundrecord',
            name='matchup',
            field=models.CharField(choices=[('pvp', 'pvp'), ('def_vs_bot', 'def_vs_bot'), ('atk_vs_bot', 'atk_vs_bot'), ('sandbox', 'sandbox')], max_length=16),
        ),
    ]
