# -*- coding: utf-8 -*-

# S-100 - accrues what an ended session earned, server side. Called when a session ends or a log lands on an ended
# session (signals.py) and by the backfill command, so the same code prices history and new sessions. Idempotent: it
# rewrites the session's own EarnedSession row from the session's current logs.
from django.db.models import Sum

from wger.manager.models import WorkoutLog, WorkoutSession

from . import earn, freezes
from .economy import effective_economy
from .models import EarnedSession


def _user_timezone(user) -> str:
    return getattr(getattr(user, 'userprofile', None), 'time_zone', '') or ''


def _required_sets_by_entry(day):
    if day is None:
        return None
    required = {}
    for slot in day.slots.all():
        for entry in slot.entries.all():
            first = entry.setsconfig_set.order_by('iteration').first()
            required[entry.id] = int(first.value) if first is not None else 1
    return required


def _release_freeze_if_dayless(session: WorkoutSession) -> None:
    """A freeze that bridged into a date goes back to the user once no earning session is left on that date."""
    user = session.user
    day_iso = earn.session_date(session.datetime_start, _user_timezone(user))
    if not EarnedSession.objects.filter(user=user, session_date=day_iso).exists():
        freezes.release(user, day_iso)


def accrue_session(session: WorkoutSession):
    """Prices `session` and stores the result; removes a stale row when the session is open or has no logs."""
    logs = list(WorkoutLog.objects.filter(session=session).order_by('date')) if session.datetime_end else []
    if not logs:
        EarnedSession.objects.filter(session=session).delete()
        _release_freeze_if_dayless(session)
        return None

    user = session.user
    gym_id = getattr(getattr(user, 'userprofile', None), 'gym_id', None)
    economy = effective_economy(gym_id)
    day_iso = earn.session_date(session.datetime_start, _user_timezone(user))

    other_dates = list(
        EarnedSession.objects.filter(user=user).exclude(session=session).values_list('session_date', flat=True)
    )
    grace = economy['streak']['grace_rest_days']
    freezes.bridge_if_needed(user, other_dates, day_iso, grace)
    streak = earn.streak_at([*other_dates, day_iso], day_iso, grace, freezes.frozen_dates(user))

    exercise_ids = {log.exercise_id for log in logs}
    history = {exercise_id: [] for exercise_id in exercise_ids}
    prior = WorkoutLog.objects.filter(user=user, exercise_id__in=exercise_ids, date__lt=session.datetime_start)
    for exercise_id, day, reps, weight, unit in prior.values_list('exercise_id', 'date', 'repetitions', 'weight', 'weight_unit_id'):
        history[exercise_id].append((day.isoformat(), reps, weight, unit))
    pr_ids = earn.pr_exercise_ids(
        [(log.exercise_id, log.repetitions, log.weight, log.weight_unit_id, log.date.isoformat()) for log in logs], history
    )

    logged_by_entry = {}
    for log in logs:
        if log.slot_entry_id is not None:
            logged_by_entry[log.slot_entry_id] = logged_by_entry.get(log.slot_entry_id, 0) + 1
    adherent = earn.is_fully_adherent(logged_by_entry, _required_sets_by_entry(session.day))

    minutes = earn.active_minutes(
        session.datetime_start, session.datetime_end, [log.date for log in logs], economy['earn']['idle_gap_cap_minutes']
    )
    priced = earn.price_session(
        economy, set_count=len(logs), pr_count=len(pr_ids), adherent=adherent, streak_length=streak, minutes=minutes
    )
    earned, _created = EarnedSession.objects.update_or_create(
        session=session,
        defaults={
            'user': user,
            'session_date': day_iso,
            'copper': priced['total'],
            'lines': priced['lines'],
            'streak_length': streak,
        },
    )
    return earned


def lifetime_copper(user) -> int:
    return EarnedSession.objects.filter(user=user).aggregate(total=Sum('copper'))['total'] or 0


def rebuild_user(user) -> int:
    """Re-prices every ended session of one user oldest to newest, so streaks build up in order. Returns the lifetime."""
    sessions = WorkoutSession.objects.filter(user=user).order_by('datetime_start', 'id')
    EarnedSession.objects.filter(user=user).delete()
    for session in sessions.select_related('user', 'day'):
        accrue_session(session)
    return lifetime_copper(user)
