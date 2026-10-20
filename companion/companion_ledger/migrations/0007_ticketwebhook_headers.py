from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_ledger', '0006_ticketwebhook_body_template'),
    ]

    operations = [
        migrations.AddField(
            model_name='ticketwebhook',
            name='headers',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
