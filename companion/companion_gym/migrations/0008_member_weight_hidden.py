import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('companion_gym', '0007_member_store_block'),
    ]

    operations = [
        migrations.CreateModel(
            name='MemberWeightHidden',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                (
                    'user',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='companion_weight_hidden',
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
    ]
