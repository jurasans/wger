from django.db import migrations, models

import wger.companion_ledger.models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_ledger', '0007_ticketwebhook_headers'),
    ]

    operations = [
        migrations.AddField(
            model_name='ticketwebhook',
            name='success_statuses',
            field=models.JSONField(blank=True, default=wger.companion_ledger.models.default_success_statuses),
        ),
    ]
