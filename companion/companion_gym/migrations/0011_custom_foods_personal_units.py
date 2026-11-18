import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('nutrition', '0037_powersync_synced_ingredient_tables'),
        ('companion_gym', '0010_saved_meals'),
    ]

    operations = [
        migrations.CreateModel(
            name='CustomFood',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=60)),
                ('portion_type', models.CharField(choices=[('grams', 'grams'), ('units', 'units')], max_length=5)),
                ('unit_name', models.CharField(default='serving', max_length=40)),
                ('unit_count', models.PositiveIntegerField(default=1)),
                ('cooked_weight_g', models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True)),
                ('total_grams', models.DecimalField(decimal_places=2, default=0, max_digits=10)),
                ('weight_unit', models.IntegerField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                (
                    'ingredient',
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='nutrition.ingredient'),
                ),
                (
                    'user',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='companion_custom_foods',
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={'ordering': ['name', 'id']},
        ),
        migrations.CreateModel(
            name='CustomFoodItem',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('amount', models.DecimalField(decimal_places=2, max_digits=8)),
                ('weight_unit', models.IntegerField(blank=True, null=True)),
                ('order', models.PositiveIntegerField(default=0)),
                (
                    'food',
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='items', to='companion_gym.customfood'),
                ),
                (
                    'ingredient',
                    models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='nutrition.ingredient'),
                ),
            ],
            options={'ordering': ['order', 'id']},
        ),
        migrations.CreateModel(
            name='PersonalUnit',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('retired_at', models.DateTimeField(blank=True, null=True)),
                (
                    'unit',
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, related_name='personal', to='nutrition.ingredientweightunit'
                    ),
                ),
                (
                    'user',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='companion_personal_units',
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
    ]
