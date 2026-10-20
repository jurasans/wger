from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_routine_versions', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='RoutineRevision',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('routine_id', models.PositiveIntegerField(unique=True)),
                ('number', models.PositiveBigIntegerField(default=0)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
