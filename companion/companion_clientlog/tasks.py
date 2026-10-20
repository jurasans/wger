# -*- coding: utf-8 -*-
from celery import shared_task
from celery.schedules import crontab

from wger.celery_configuration import app

from . import events, reports

PRUNE_EVERY_SECONDS = 24 * 3600.0


@shared_task
def prune_client_errors():
    return reports.prune()


@shared_task
def archive_client_events():
    return events.archive_old_weeks()


@app.on_after_finalize.connect
def setup_periodic_tasks(sender, **kwargs):
    sender.add_periodic_task(PRUNE_EVERY_SECONDS, prune_client_errors.s(), name='Prune old client error reports')
    sender.add_periodic_task(crontab(day_of_week=1, hour=3, minute=30), archive_client_events.s(), name='Archive old client events to CSV')
