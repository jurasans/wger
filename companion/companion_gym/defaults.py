# -*- coding: utf-8 -*-

# The check-ins the app has always prompted with (morning weight + sleep cards,
# the bi-weekly measurements card). Seeded as real per-gym rows so managers can
# list, rename and deactivate them like any other item. `metric` is the fixed
# hook the client logs to - renaming a default only changes its label.
DEFAULT_CHECKIN_ITEMS = {
    'weight': {'kind': 'daily', 'name': 'Weight', 'unit': 'kg', 'value_type': 'number', 'order': 0, 'metric': 'weight'},
    'sleep': {'kind': 'daily', 'name': 'Sleep Hours', 'unit': 'hours', 'value_type': 'number', 'order': 1, 'metric': 'Sleep Hours'},
    'body_measurements': {
        'kind': 'biweekly',
        'name': 'Body measurements and progress photos',
        'unit': '',
        'value_type': 'number',
        'order': 0,
        'metric': 'body_measurements',
    },
}


def seed_default_checkin_items(gym_id):
    from .models import GymCheckInItem

    existing = set(GymCheckInItem.objects.filter(gym_id=gym_id).exclude(default_key='').values_list('default_key', flat=True))
    for key, spec in DEFAULT_CHECKIN_ITEMS.items():
        if key not in existing:
            GymCheckInItem.objects.get_or_create(
                gym_id=gym_id,
                default_key=key,
                defaults={f: spec[f] for f in ('kind', 'name', 'unit', 'value_type', 'order')},
            )
