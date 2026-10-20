# -*- coding: utf-8 -*-

# wger-companion S-163 - "did you forget to end your workout?". A session is forgotten when it is still open and nothing
# has been logged on it for IDLE_HOURS (sets reach the server through the app's ~10-minute sync and at End Session, so the
# last logged set is the only signal the server has that the user is still training). One reminder, one more after
# REPEAT_HOURS if it was ignored, and none once the session is old enough that it is plainly abandoned.
from datetime import datetime, timedelta

from django.db.models import Max

from wger.manager.models import WorkoutSession

IDLE_HOURS = 3
REPEAT_HOURS = 12
GIVE_UP_HOURS = 72


def forgotten_sessions(user, now: datetime):
    """[{'session', 'idle', 'elapsed'}] for the user's open sessions that have been idle long enough."""
    found = []
    open_sessions = WorkoutSession.objects.filter(user=user, datetime_end__isnull=True, datetime_start__isnull=False).annotate(
        last_log=Max('logs__date')
    )
    for session in open_sessions:
        last_activity = max(filter(None, [session.datetime_start, session.last_log]))
        idle = now - last_activity
        if timedelta(hours=IDLE_HOURS) <= idle <= timedelta(hours=GIVE_UP_HOURS):
            found.append({'session': session, 'idle': idle, 'elapsed': now - session.datetime_start})
    return found


def elapsed_label(elapsed: timedelta) -> str:
    minutes = int(elapsed.total_seconds() // 60)
    return f'{minutes} min' if minutes < 60 else f'{minutes // 60} h {minutes % 60:02d} min'
