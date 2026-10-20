import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_gym', '0001_initial'),
        ('gym', '0008_auto_20190618_1617'),
    ]

    operations = [
        migrations.AddField(
            model_name='gymcheckinitem',
            name='active',
            field=models.BooleanField(default=True),
        ),
        migrations.CreateModel(
            name='GymTicketDefinition',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('name', models.CharField(max_length=100)),
                ('description', models.CharField(blank=True, max_length=500)),
                ('price_copper', models.PositiveIntegerField()),
                ('enabled', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('gym', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='ticket_definitions', to='gym.gym')),
            ],
            options={
                'ordering': ['created_at'],
            },
        ),
    ]
