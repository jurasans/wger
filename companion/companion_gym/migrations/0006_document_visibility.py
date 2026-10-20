import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('gym', '0008_auto_20190618_1617'),
        ('companion_gym', '0005_member_invite_and_audit'),
    ]

    operations = [
        migrations.CreateModel(
            name='DocumentVisibility',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('visible_to_member', models.BooleanField(default=False)),
                (
                    'document',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='companion_visibility',
                        to='gym.userdocument',
                    ),
                ),
            ],
        ),
    ]
