# -*- coding: utf-8 -*-

# S-100 - hooks into wger's own session/log saves (the same events its trophies app listens to) so earnings accrue on
# the server the moment a session ends, without editing any wger view or model.
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from wger.manager.models import WorkoutLog, WorkoutSession
from wger.utils.helpers import disable_for_loaddata

from . import earn, freezes, webhooks
from .accrual import _user_timezone, accrue_session
from .models import LedgerEntry


def _accrue_later(session_id):
    def run():
        session = WorkoutSession.objects.select_related('user', 'day').filter(pk=session_id).first()
        if session is not None:
            accrue_session(session)

    transaction.on_commit(run)


@receiver(post_save, sender=WorkoutSession)
@disable_for_loaddata
def session_saved(sender, instance, **kwargs):
    _accrue_later(instance.pk)


@receiver(post_save, sender=WorkoutLog)
@disable_for_loaddata
def log_saved(sender, instance, **kwargs):
    if instance.session_id:
        _accrue_later(instance.session_id)


@receiver(post_delete, sender=WorkoutLog)
def log_deleted(sender, instance, **kwargs):
    if instance.session_id:
        _accrue_later(instance.session_id)


@receiver(post_delete, sender=WorkoutSession)
def session_deleted(sender, instance, **kwargs):
    # A cancelled session takes its coins with it (EarnedSession cascades); a freeze it consumed goes back.
    user = instance.user
    day_iso = earn.session_date(instance.datetime_start, _user_timezone(user))
    from .models import EarnedSession

    if not EarnedSession.objects.filter(user=user, session_date=day_iso).exists():
        freezes.release(user, day_iso)


@receiver(post_save, sender=LedgerEntry)
@disable_for_loaddata
def ticket_consumed(sender, instance, created, **kwargs):
    if created and instance.kind in (LedgerEntry.Kind.CONSUME, LedgerEntry.Kind.PURCHASE):
        webhooks.queue_for_consume(instance)
