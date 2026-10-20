# -*- coding: utf-8 -*-

# wger-companion S-11 - the companion's former client-side badges (src/gamification/badges.ts) as ordinary wger Trophy
# rows, evaluated server-side by wger's own trophy service. Rows are matched by name, so re-running (or an admin having
# renamed one) never duplicates. wger already ships "Unstoppable" (30-day streak) and session-count trophies up to
# 1000, so only the companion's 250-session, 7/100-day streak and PR/volume/photo/routine/store badges are added.
from django.db import migrations

# name, description, trophy_type, checker_class, checker_params, is_progressive, order
SEED = [
    ('Quarter Thousand', 'Complete 250 workouts.', 'count', 'workout_count_based', {'count': 250}, True),
    ('Week on Fire', 'Train on 7 days in a row.', 'sequence', 'streak', {'days': 7}, True),
    ('Century Streak', 'Train on 100 days in a row.', 'sequence', 'streak', {'days': 100}, True),
    ('First Record', 'Set your first personal record.', 'count', 'companion_pr_count', {'count': 1}, True),
    ('Record Breaker', 'Set 10 personal records.', 'count', 'companion_pr_count', {'count': 10}, True),
    ('Record Machine', 'Set 50 personal records.', 'count', 'companion_pr_count', {'count': 50}, True),
    ('Heavy Session', 'Lift 1,000 kg in a single session.', 'volume', 'companion_session_volume', {'kg': 1000}, True),
    ('Mountain Session', 'Lift 10,000 kg in a single session.', 'volume', 'companion_session_volume', {'kg': 10000}, True),
    ('Full Gallery', 'Fill all 6 progress-photo slots on one date.', 'other', 'companion_photo_slots', {'slots': 6}, True),
    ('Whole Routine', 'Set a personal record on every exercise of your current routine.', 'other', 'companion_routine_all_pr', {}, True),
    ('First Purchase', 'Buy something in the store.', 'other', 'companion_ledger_purchases', {'count': 1}, True),
    ('Big Spender', 'Spend 10 gold in the store.', 'other', 'companion_ledger_spend', {'copper': 100000}, True),
]
FIRST_ORDER = 1000


def seed(apps, schema_editor):
    Trophy = apps.get_model('trophies', 'Trophy')
    for index, (name, description, trophy_type, checker, params, progressive) in enumerate(SEED):
        Trophy.objects.get_or_create(
            name=name,
            defaults=dict(
                description=description,
                trophy_type=trophy_type,
                checker_class=checker,
                checker_params=params,
                is_progressive=progressive,
                order=FIRST_ORDER + index,
            ),
        )


def unseed(apps, schema_editor):
    Trophy = apps.get_model('trophies', 'Trophy')
    Trophy.objects.filter(name__in=[row[0] for row in SEED], order__gte=FIRST_ORDER).delete()


class Migration(migrations.Migration):
    dependencies = [('trophies', '0003_migrate_context_data_uuids')]

    operations = [migrations.RunPython(seed, unseed)]
