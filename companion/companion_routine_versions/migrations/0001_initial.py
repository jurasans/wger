import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='RoutineVersion',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('routine_id', models.PositiveIntegerField(db_index=True)),
                ('number', models.PositiveIntegerField()),
                ('yaml', models.TextField()),
                ('checksum', models.CharField(max_length=16)),
                ('kind', models.CharField(choices=[('baseline', 'baseline'), ('edit', 'edit'), ('apply', 'apply'), ('import', 'import'), ('restore', 'restore')], max_length=16)),
                ('author_name', models.CharField(max_length=150)),
                ('message', models.CharField(blank=True, default='', max_length=200)),
                ('tag', models.CharField(blank=True, default='', max_length=40)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('author', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='children', to='companion_routine_versions.routineversion')),
                ('restored_from', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='restores', to='companion_routine_versions.routineversion')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='companion_routine_versions', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['-number'],
                'constraints': [models.UniqueConstraint(fields=('user', 'routine_id', 'number'), name='companion_routine_version_number')],
            },
        ),
    ]
