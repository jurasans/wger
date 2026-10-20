# -*- coding: utf-8 -*-

# wger-companion S-141 - "your streak is about to break". The streak survives `grace_rest_days` rest days between two
# sessions, so the last day a session still continues it is last_session + grace + 1; the warning goes out on that day,
# in the last WINDOW_HOURS before the user's local midnight, if they have not trained yet.
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings

from wger.companion_ledger import earn, freezes
from wger.companion_ledger.economy import effective_economy
from wger.companion_ledger.models import EarnedSession

WINDOW_HOURS = 3
MIN_STREAK = 2


def streak_at_risk(user, now: datetime):
    """{'streak': n, 'hours_left': h} when the user's streak ends at the coming local midnight, else None."""
    profile = getattr(user, 'userprofile', None)
    zone = ZoneInfo(getattr(profile, 'time_zone', '') or settings.TIME_ZONE)
    local_now = now.astimezone(zone)
    today = local_now.date()

    dates = list(EarnedSession.objects.filter(user=user).values_list('session_date', flat=True))
    if not dates:
        return None
    last = max(dates)
    grace = effective_economy(getattr(profile, 'gym_id', None))['streak']['grace_rest_days']
    if date.fromisoformat(last) + timedelta(days=grace + 1) != today:
        return None

    length = earn.streak_at(dates, last, grace, freezes.frozen_dates(user))
    midnight = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    hours_left = (midnight - local_now).total_seconds() / 3600
    if length < MIN_STREAK or hours_left > WINDOW_HOURS:
        return None
    return {'streak': length, 'hours_left': hours_left, 'day': today.isoformat()}
