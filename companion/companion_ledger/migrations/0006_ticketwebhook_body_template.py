from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_ledger', '0005_ticket_webhooks'),
    ]

    operations = [
        migrations.AddField(
            model_name='ticketwebhook',
            name='body_template',
            field=models.TextField(blank=True, default=''),
        ),
    ]
