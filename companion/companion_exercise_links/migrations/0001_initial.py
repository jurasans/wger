import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('exercises', '0040_alter_exercise_license_author_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='ExerciseVideoLink',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('url', models.URLField(max_length=500)),
                ('created', models.DateTimeField(auto_now_add=True)),
                (
                    'added_by',
                    models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL),
                ),
                (
                    'exercise',
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='companion_video_links', to='exercises.exercise'),
                ),
            ],
            options={
                'ordering': ('id',),
                'constraints': [models.UniqueConstraint(fields=('exercise', 'url'), name='companion_exercise_link_once')],
            },
        ),
    ]
