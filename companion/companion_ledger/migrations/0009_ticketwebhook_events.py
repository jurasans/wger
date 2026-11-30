from django.db import migrations, models

import wger.companion_ledger.models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_ledger', '0008_ticketwebhook_success_statuses'),
    ]

    operations = [
        migrations.AddField(
            model_name='ticketwebhook',
            name='events',
            field=models.JSONField(blank=True, default=wger.companion_ledger.models.default_events),
        ),
    ]
