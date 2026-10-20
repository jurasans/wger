import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_ledger', '0002_alter_ledgerentry_kind'),
        ('manager', '0029_alter_workoutsession_options_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='EarnedSession',
            fields=[
                (
                    'session',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        related_name='companion_earning',
                        serialize=False,
                        to='manager.workoutsession',
                    ),
                ),
                ('session_date', models.CharField(max_length=10)),
                ('copper', models.PositiveIntegerField()),
                ('lines', models.JSONField(default=list)),
                ('streak_length', models.PositiveIntegerField(default=0)),
                ('earned_at', models.DateTimeField(auto_now=True)),
                (
                    'user',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='companion_earned_sessions',
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                'indexes': [models.Index(fields=['user', 'session_date'], name='companion_l_user_id_5c1d2e_idx')],
            },
        ),
    ]
