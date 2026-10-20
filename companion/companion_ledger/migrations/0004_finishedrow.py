import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_ledger', '0003_earnedsession'),
        ('manager', '0029_alter_workoutsession_options_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='FinishedRow',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('row_key', models.CharField(max_length=100)),
                (
                    'log',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name='+', to='manager.workoutlog'
                    ),
                ),
                (
                    'session',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name='+', to='manager.workoutsession'
                    ),
                ),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('session', 'row_key'), name='companion_finished_row_unique')],
            },
        ),
    ]
