from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_ledger', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='ledgerentry',
            name='kind',
            field=models.CharField(
                choices=[('purchase', 'Purchase'), ('consume', 'Consume'), ('refund', 'Refund')], max_length=16
            ),
        ),
    ]
