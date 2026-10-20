# -*- coding: utf-8 -*-

# S-130 - ticket webhook delivery on the celery worker. The immediate task is queued when a consume commits; the beat
# sweep re-delivers whatever is due (retries with backoff, or rows the immediate task never got to).
from celery import shared_task

from wger.celery_configuration import app

from . import webhooks

SWEEP_EVERY_SECONDS = 60.0


@shared_task
def deliver_webhook(delivery_id):
    webhooks.attempt(delivery_id)


@shared_task
def sweep_webhooks():
    webhooks.deliver_due()


@app.on_after_finalize.connect
def setup_periodic_tasks(sender, **kwargs):
    sender.add_periodic_task(SWEEP_EVERY_SECONDS, sweep_webhooks.s(), name='Deliver due ticket webhooks')
