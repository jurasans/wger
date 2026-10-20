import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('gym', '0008_auto_20190618_1617'),
        ('companion_gym', '0003_checkin_default_key'),
    ]

    operations = [
        migrations.CreateModel(
            name='GymEconomyVersion',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('name', models.CharField(max_length=100)),
                ('values', models.JSONField(default=dict)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('published_at', models.DateTimeField(blank=True, null=True)),
                (
                    'gym',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name='economy_versions', to='gym.gym'
                    ),
                ),
            ],
            options={'ordering': ['-updated_at']},
        ),
    ]
