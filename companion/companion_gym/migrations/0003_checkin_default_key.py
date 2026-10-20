from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_gym', '0002_active_and_ticket_definitions'),
    ]

    operations = [
        migrations.AddField(
            model_name='gymcheckinitem',
            name='default_key',
            field=models.CharField(blank=True, default='', max_length=32),
        ),
        migrations.AddConstraint(
            model_name='gymcheckinitem',
            constraint=models.UniqueConstraint(
                condition=models.Q(('default_key', ''), _negated=True),
                fields=('gym', 'default_key'),
                name='companion_gym_checkin_default_unique',
            ),
        ),
    ]
