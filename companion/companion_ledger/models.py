# -*- coding: utf-8 -*-

# wger-companion S-15/S-16 - coin shop foundation + server-side purchase/
# consumption ledger. See wger-companion's own SPEC_STUBS.md S-15/S-16 for
# the full design and the owner decisions this implements:
# - ledger lives here, in-fork, not a standalone service (S-16 A1)
# - server validates balance and rejects overspend (S-16 A2)
# - spentCopper is purely ledger-derived, never a local increment (S-15 A1)
# - one unified item model across curated/personal/trainer_consumable
#   kinds (S-15 A3) - curated items are NOT stored here, they stay in the
#   SPA's static shopCatalog.ts; only the two genuinely dynamic kinds
#   (user- and trainer/manager-defined) need a real table.
import uuid

from django.conf import settings
from django.db import models


class ItemDefinition(models.Model):
    """A user- or trainer/manager-defined purchasable item (S-21, S-24,
    S-25). Curated (app-owner) items are a static list in the SPA and never
    get a row here - kind is deliberately restricted to the two dynamic
    ones."""

    class Kind(models.TextChoices):
        PERSONAL = 'personal', 'Personal'
        TRAINER_CONSUMABLE = 'trainer_consumable', 'Trainer-consumable'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=32, choices=Kind.choices)
    name = models.CharField(max_length=200)
    price_copper = models.PositiveIntegerField()
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_item_definitions')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_ledger'


class LedgerEntry(models.Model):
    """Append-only purchase/consumption record. `id` is client-generated
    (a UUID minted at the moment "buy"/"use" is tapped) and doubles as the
    idempotency key: a retried write with the same id must return the
    existing row rather than double-charging - enforced by this being the
    primary key, not a separate unique constraint. `item_key` is either a
    curated item's static key (from the SPA's shopCatalog.ts) or an
    ItemDefinition.id - deliberately a plain string, not a FK, since it can
    point at either.

    `user`/`identity` are always resolved server-side from the
    authenticated request, never trusted from the request body - that's
    what makes "server validates balance server-side" actually true."""

    class Kind(models.TextChoices):
        PURCHASE = 'purchase', 'Purchase'
        CONSUME = 'consume', 'Consume'
        REFUND = 'refund', 'Refund'

    id = models.UUIDField(primary_key=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_ledger_entries')
    kind = models.CharField(max_length=16, choices=Kind.choices)
    item_key = models.CharField(max_length=200)
    cost_copper = models.PositiveIntegerField()
    at = models.DateTimeField(auto_now_add=True)
    meta = models.JSONField(null=True, blank=True)

    class Meta:
        app_label = 'companion_ledger'
        indexes = [
            models.Index(fields=['user', 'kind']),
        ]


class EarnedSession(models.Model):
    """S-100 - the coins one ended session earned, priced once from its own logs and the gym's economy at that moment
    (never revisited when the sheet changes later, same as the SPA's own rule). Lifetime earnings are the sum of these
    rows, so the server - not the client - decides what a user may spend. The row follows its session: deleting a
    cancelled session removes its coins."""

    session = models.OneToOneField(
        'manager.WorkoutSession', primary_key=True, on_delete=models.CASCADE, related_name='companion_earning'
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_earned_sessions')
    session_date = models.CharField(max_length=10)
    copper = models.PositiveIntegerField()
    lines = models.JSONField(default=list)
    streak_length = models.PositiveIntegerField(default=0)
    earned_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'companion_ledger'
        indexes = [models.Index(fields=['user', 'session_date'])]


class FinishedRow(models.Model):
    """S-124 - which client row became which WorkoutLog, so replaying a session finish (a retry, a second device, a
    double tap) hands back the same logs instead of writing the sets again. Follows its session and its log."""

    session = models.ForeignKey('manager.WorkoutSession', on_delete=models.CASCADE, related_name='+')
    row_key = models.CharField(max_length=100)
    log = models.ForeignKey('manager.WorkoutLog', on_delete=models.CASCADE, related_name='+')

    class Meta:
        app_label = 'companion_ledger'
        constraints = [models.UniqueConstraint(fields=['session', 'row_key'], name='companion_finished_row_unique')]


def default_success_statuses():
    return [200]


def default_events():
    return ['ticket.consumed']


class TicketWebhook(models.Model):
    """S-130 - the automation attached to one ticket definition: when a copy is consumed (and, if `events` says so,
    bought) the server POSTs to `url`.
    `scope` 'gym' is a gym ticket definition (configured by gym staff), 'personal' is a ticket a member defined for
    themselves (configured by that member). One webhook per definition."""

    class Scope(models.TextChoices):
        GYM = 'gym', 'Gym'
        PERSONAL = 'personal', 'Personal'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket_def_id = models.CharField(max_length=64, unique=True)
    scope = models.CharField(max_length=16, choices=Scope.choices)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_ticket_webhooks')
    gym = models.ForeignKey('gym.Gym', null=True, blank=True, on_delete=models.CASCADE, related_name='+')
    url = models.URLField(max_length=500)
    secret = models.CharField(max_length=64)
    enabled = models.BooleanField(default=True)
    body_template = models.TextField(blank=True, default='')
    headers = models.JSONField(blank=True, default=dict)
    # HTTP statuses that count as delivered (some endpoints, e.g. a Google Apps Script web app, answer a POST with 302).
    success_statuses = models.JSONField(blank=True, default=default_success_statuses)
    events = models.JSONField(blank=True, default=default_events)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'companion_ledger'


class WebhookDelivery(models.Model):
    """S-130 - the outbox row of one consumption or purchase, created in the same transaction as that entry (`consume`
    is one-to-one, so an entry can never queue twice) and retried by the worker until the endpoint answers 200."""

    class State(models.TextChoices):
        PENDING = 'pending', 'Pending'
        DELIVERED = 'delivered', 'Delivered'
        FAILED = 'failed', 'Failed'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    webhook = models.ForeignKey(TicketWebhook, on_delete=models.CASCADE, related_name='deliveries')
    consume = models.OneToOneField(LedgerEntry, on_delete=models.CASCADE, related_name='webhook_delivery')
    payload = models.JSONField()
    state = models.CharField(max_length=16, choices=State.choices, default=State.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField()
    give_up_at = models.DateTimeField()
    last_status = models.PositiveIntegerField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'companion_ledger'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['state', 'next_attempt_at'])]
