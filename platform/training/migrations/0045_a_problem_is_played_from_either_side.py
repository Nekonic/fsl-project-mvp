from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0044_a_record_keeps_its_problem_s_title'),
    ]

    operations = [
        migrations.AlterField(
            model_name='problem',
            name='side',
            field=models.CharField(max_length=8, default='both'),
        ),
        migrations.RemoveField(
            model_name='problem',
            name='side',
        ),
    ]
