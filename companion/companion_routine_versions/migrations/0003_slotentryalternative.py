import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('companion_routine_versions', '0002_routinerevision'),
        ('exercises', '0040_alter_exercise_license_author_and_more'),
        ('manager', '0029_alter_workoutsession_options_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='SlotEntryAlternative',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('order', models.PositiveSmallIntegerField()),
                ('exercise', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='exercises.exercise')),
                ('slot_entry', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='companion_alternatives', to='manager.slotentry')),
            ],
            options={
                'ordering': ('order', 'id'),
                'constraints': [models.UniqueConstraint(fields=('slot_entry', 'exercise'), name='companion_slot_entry_alternative_unique')],
            },
        ),
    ]
