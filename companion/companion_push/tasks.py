# -*- coding: utf-8 -*-
from datetime import timedelta

from celery import shared_task
from celery.schedules import crontab
from django.contrib.auth.models import User
from django.utils import timezone

from wger.celery_configuration import app

from . import forgotten_session, service, streak_risk
from .models import PushSent


@shared_task
def send_streak_warnings():
    """Hourly. Each user is warned at most once per day; quiet hours skip the warning rather than delay it."""
    now = timezone.now()
    sent = 0
    for user in User.objects.filter(companion_push_subscriptions__isnull=False).distinct():
        risk = streak_risk.streak_at_risk(user, now)
        if risk is None or not service.claim(user, 'streak_risk', risk['day']):
            continue
        title, body = service.message_for(user, 'streak_risk', streak=risk['streak'])
        sent += service.notify(user, 'streak_risk', title, body, '/go/routines', 'streak_risk')
    return sent


@shared_task
def send_forgotten_session_reminders():
    """Hourly. One reminder per forgotten session and a second REPEAT_HOURS later. Unlike the streak warning, a reminder
    held back by quiet hours or a missing device is retried on the next run: it is claimed only once a device took it."""
    now = timezone.now()
    sent = 0
    for user in User.objects.filter(companion_push_subscriptions__isnull=False).distinct():
        for found in forgotten_session.forgotten_sessions(user, now):
            session = found['session']
            first = PushSent.objects.filter(user=user, kind='session_forgotten', key=f'{session.pk}:1').first()
            if first is None:
                key = f'{session.pk}:1'
            elif now - first.created_at >= timedelta(hours=forgotten_session.REPEAT_HOURS):
                key = f'{session.pk}:2'
            else:
                continue
            if PushSent.objects.filter(user=user, kind='session_forgotten', key=key).exists():
                continue
            day = getattr(session.day, 'name', '') or getattr(session.routine, 'name', '')
            title, body = service.message_for(user, 'session_forgotten', day=day, elapsed=forgotten_session.elapsed_label(found['elapsed']))
            if service.notify(user, 'session_forgotten', title, body, '/go/resume_session', 'session_forgotten'):
                service.claim(user, 'session_forgotten', key)
                sent += 1
    return sent


@app.on_after_finalize.connect
def setup_periodic_tasks(sender, **kwargs):
    sender.add_periodic_task(crontab(minute=7), send_streak_warnings.s(), name='Warn about streaks that are about to break')
    sender.add_periodic_task(crontab(minute=37), send_forgotten_session_reminders.s(), name='Remind users about forgotten open sessions')
