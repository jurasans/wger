# -*- coding: utf-8 -*-

# S-157 - which check-ins a member has answered, for the trainer roster and the member page. Read-only and derived
# from the member's logged measurement rows (the same upserts the check-in cards write), so it needs no state of its
# own. Only whether an item has an entry on a day is exposed, never the value. A card the member snoozed or dismissed
# is client-local and invisible here, so it counts as not answered. "Day" is the member's own calendar day in their
# profile time zone, the zone the measurement upsert already uses for "today".
from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Max, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.companion_settings.models import CompanionUserSettings
from wger.gym.models import Gym
from wger.measurements.models import Measurement
from wger.measurements.models.category import MetricType

from .defaults import DEFAULT_CHECKIN_ITEMS
from .measurement_views import _user_zone
from .member_admin_views import _manageable
from .models import GymCheckInItem, MemberItemOptOut
from .views import _gym_id, _is_trainer

WINDOW_DAYS = 7
BIWEEKLY_DAYS = 14
# Mirrors the body-zoned DEFAULT_METRICS of the SPA (src/utils/metricCategories.ts): any entry in one of these
# categories counts as a body measurement, exactly as the client's bi-weekly due check does.
BODY_MEASUREMENT_NAMES = [
    'Neck',
    'Shoulder Width',
    'Chest',
    'Upper Belly Circumference',
    'Lower Belly Circumference',
    'Left Bicep',
    'Right Bicep',
    'Left Forearm',
    'Right Forearm',
    'Hip Width',
    'Left Thigh',
    'Right Thigh',
    'Left Calf',
    'Right Calf',
]
WEIGHT_KEY = ('weight',)


def _metric_key(item):
    """What an answer to this item is logged under: body weight, a fixed default metric, or a category named after it."""
    if item.default_key == 'weight':
        return WEIGHT_KEY
    if item.default_key:
        return ('name', DEFAULT_CHECKIN_ITEMS[item.default_key]['metric'])
    return ('name', item.name)


def _gym_items(gym_id):
    """Active items of the gym, with a stand-in for each built-in the gym has no row for yet (the client keeps those
    on as well, and this endpoint must not write)."""
    rows = list(GymCheckInItem.objects.filter(gym_id=gym_id, active=True))
    known = set(GymCheckInItem.objects.filter(gym_id=gym_id).exclude(default_key='').values_list('default_key', flat=True))
    for key, spec in DEFAULT_CHECKIN_ITEMS.items():
        if key not in known:
            rows.append(GymCheckInItem(id=None, gym_id=gym_id, default_key=key, kind=spec['kind'], name=spec['name'], order=spec['order']))
    return rows


def _opt_outs(gym_id, user_ids):
    out = defaultdict(set)
    rows = MemberItemOptOut.objects.filter(item__gym_id=gym_id, user_id__in=user_ids).values_list('item_id', 'user_id')
    for item_id, user_id in rows:
        out[user_id].add(item_id)
    return out


def _entry_days(users, items):
    """({user_id: {metric key: {local dates with an entry in the window}}}, {user_id: zone})."""
    zones = {u.id: _user_zone(u) for u in users}
    names = {_metric_key(i)[1] for i in items if _metric_key(i) != WEIGHT_KEY}
    since = timezone.now() - timedelta(days=WINDOW_DAYS + 2)
    rows = (
        Measurement.objects.filter(category__user_id__in=zones, date__gte=since)
        .filter(Q(category__metric_type=MetricType.BODY_WEIGHT, category__is_official=True) | Q(category__name__in=names))
        .values_list('category__user_id', 'category__name', 'category__metric_type', 'category__is_official', 'date')
    )
    days = defaultdict(lambda: defaultdict(set))
    for user_id, name, metric_type, official, date in rows:
        local = timezone.localtime(date, zones[user_id]).date()
        if metric_type == MetricType.BODY_WEIGHT and official:
            days[user_id][WEIGHT_KEY].add(local)
        days[user_id][('name', name)].add(local)
    return days, zones


def _last_entries(user_ids, names):
    """{user_id: {category name: latest entry datetime}}."""
    out = defaultdict(dict)
    rows = (
        Measurement.objects.filter(category__user_id__in=user_ids, category__name__in=names)
        .values('category__user_id', 'category__name')
        .annotate(last=Max('date'))
    )
    for row in rows:
        out[row['category__user_id']][row['category__name']] = row['last']
    return out


def _prompted_on(user_ids):
    """{user_id: the day the member last completed or hid the bi-weekly card}, from the settings blob the app syncs it
    to (`biweeklyPromptedOn`). The card is client-local otherwise; a missing or malformed value counts as never."""
    out = {}
    for user_id, data in CompanionUserSettings.objects.filter(user_id__in=user_ids).values_list('user_id', 'data'):
        try:
            out[user_id] = date.fromisoformat(str((data or {}).get('biweeklyPromptedOn')))
        except ValueError:
            pass
    return out


def _biweekly_status(last, zone, today, prompted_on=None):
    """When the measurements are next required: BIWEEKLY_DAYS after the later of the last measurement and the day the
    member completed or hid the card, as the member's own app counts it. `days_until` is negative once overdue; both
    dates are null when there is neither a measurement nor a prompt (due now)."""
    day = timezone.localtime(last, zone).date() if last is not None else None
    anchor = max((d for d in (day, prompted_on) if d is not None), default=None)
    if anchor is None:
        return {'last': None, 'days_since': None, 'due': True, 'next_due': None, 'days_until': None}
    next_due = anchor + timedelta(days=BIWEEKLY_DAYS)
    return {
        'last': day.isoformat() if day else None,
        'days_since': (today - day).days if day else None,
        'due': next_due <= today,
        'next_due': next_due.isoformat(),
        'days_until': (next_due - today).days,
    }


def _member_status(zone, items, opted_out, entry_days, last_entries, prompted_on=None):
    today = timezone.localtime(timezone.now(), zone).date()
    window = [today - timedelta(days=n) for n in range(WINDOW_DAYS - 1, -1, -1)]
    mine = [i for i in items if i.id is None or i.id not in opted_out]
    daily = []
    for item in (i for i in mine if i.kind == GymCheckInItem.Kind.DAILY):
        answered = entry_days.get(_metric_key(item), set())
        daily.append(
            {'id': str(item.id) if item.id else None, 'default_key': item.default_key, 'name': item.name, 'days': [d in answered for d in window]}
        )
    biweekly = []
    for item in (i for i in mine if i.kind == GymCheckInItem.Kind.BIWEEKLY):
        if item.default_key == 'body_measurements':
            last = max((last_entries[n] for n in BODY_MEASUREMENT_NAMES if n in last_entries), default=None)
        else:
            last = last_entries.get(item.name)
        biweekly.append(
            {
                'id': str(item.id) if item.id else None,
                'default_key': item.default_key,
                'name': item.name,
                **_biweekly_status(last, zone, today, prompted_on if item.default_key == 'body_measurements' else None),
            }
        )
    return today, window, daily, biweekly


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def roster_checkins(request):
    """Per member of the requester's gym: how many of today's daily check-ins are answered and the state of the
    bi-weekly body measurements (null when that default is off or the member opted out of it)."""
    if not _is_trainer(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    gym_id = _gym_id(request)
    if not gym_id:
        return Response({'members': []})
    users = list(Gym.objects.get_members(gym_id).select_related('userprofile'))
    items = _gym_items(gym_id)
    opt_outs = _opt_outs(gym_id, [u.id for u in users])
    days, zones = _entry_days(users, items)
    last_entries = _last_entries([u.id for u in users], BODY_MEASUREMENT_NAMES)
    prompted = _prompted_on([u.id for u in users])
    members = []
    for user in users:
        _today, _window, daily, biweekly = _member_status(
            zones[user.id], items, opt_outs[user.id], days[user.id], last_entries[user.id], prompted.get(user.id)
        )
        body = next((b for b in biweekly if b['default_key'] == 'body_measurements'), None)
        members.append(
            {
                'id': user.id,
                'daily': {'answered': sum(1 for d in daily if d['days'][-1]), 'total': len(daily)},
                'biweekly': {k: body[k] for k in ('last', 'days_since', 'due', 'next_due', 'days_until')} if body else None,
            }
        )
    return Response({'members': members})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def member_checkins(request, user_id):
    """One member's items one by one: the last 7 local days (oldest first, the last one is today) as answered or
    not for each daily item, and the last-measured state of each bi-weekly item."""
    user = _manageable(request, user_id)
    if user is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    gym_id = _gym_id(request)
    items = _gym_items(gym_id)
    opt_outs = _opt_outs(gym_id, [user.id])
    days, zones = _entry_days([user], items)
    names = BODY_MEASUREMENT_NAMES + [i.name for i in items if i.kind == GymCheckInItem.Kind.BIWEEKLY and not i.default_key]
    last_entries = _last_entries([user.id], names)
    today, window, daily, biweekly = _member_status(
        zones[user.id], items, opt_outs[user.id], days[user.id], last_entries[user.id], _prompted_on([user.id]).get(user.id)
    )
    return Response({'today': today.isoformat(), 'dates': [d.isoformat() for d in window], 'daily': daily, 'biweekly': biweekly})
