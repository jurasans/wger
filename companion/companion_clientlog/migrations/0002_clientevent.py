import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_clientlog', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ClientEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created', models.DateTimeField(db_index=True)),
                ('name', models.CharField(db_index=True, max_length=60)),
                ('props', models.JSONField(blank=True, default=dict)),
                ('path', models.CharField(blank=True, default='', max_length=300)),
                ('bundle_hash', models.CharField(blank=True, default='', max_length=40)),
                ('visit_id', models.CharField(blank=True, db_index=True, default='', max_length=40)),
                ('username', models.CharField(blank=True, db_index=True, default='', max_length=150)),
                ('trainer_username', models.CharField(blank=True, default='', max_length=150)),
                ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
