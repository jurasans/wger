# -*- coding: utf-8 -*-

# S-130 - ticket webhooks. A consumption of a ticket whose definition has a webhook queues one delivery (an outbox row
# created in the consume's own transaction); the celery worker POSTs it, signed, and retries with backoff until the
# endpoint answers 200 or three days have passed. Everything here is plain functions so it can be tested without celery.
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import socket
import uuid
from datetime import timedelta
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import LedgerEntry, TicketWebhook, WebhookDelivery

TICKET_COPY_PREFIX = 'ticket:'
TICKET_DEF_PREFIX = 'ticket_def:'
GIVE_UP_AFTER = timedelta(days=3)
MAX_BACKOFF_SECONDS = 3600
FIRST_BACKOFF_SECONDS = 30
LEASE = timedelta(minutes=2)
REQUEST_TIMEOUT = (5, 10)
SWEEP_LIMIT = 50
MAX_BODY_TEMPLATE = 4000
MAX_HEADERS = 10
MAX_HEADER_VALUE = 500
HEADER_NAME = re.compile(r"^[A-Za-z0-9-]{1,64}$")
RESERVED_HEADERS = {'host', 'content-length', 'transfer-encoding', 'connection'}
PLACEHOLDER = re.compile(r'\{\{\s*([a-z_.]+)\s*\}\}')


class BadTarget(Exception):
    """The URL is not one the server may call; `code` is a stable machine-readable reason."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def allow_private_targets() -> bool:
    return bool(getattr(settings, 'COMPANION_WEBHOOK_ALLOW_PRIVATE', False))


def _is_internal(address) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified


def validate_target(url: str) -> None:
    """Refuses anything but http(s) to a public host, unless the instance admin allowed private targets. Checked when
    the webhook is saved and again right before each delivery (a name can start resolving somewhere else later)."""
    parts = urlparse(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise BadTarget('url_scheme')
    if parts.username or parts.password:
        raise BadTarget('url_credentials')
    if allow_private_targets():
        return
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parts.hostname, parts.port or 443)}
    except socket.gaierror:
        raise BadTarget('url_unresolvable')
    if not addresses or any(_is_internal(a) for a in addresses):
        raise BadTarget('url_private')


def new_secret() -> str:
    return secrets.token_hex(24)


def sign(secret: str, body: bytes) -> str:
    return 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def backoff_seconds(attempts: int) -> int:
    """Wait after the Nth failed attempt: 30s, 1m, 2m, 4m ... capped at an hour."""
    return min(MAX_BACKOFF_SECONDS, FIRST_BACKOFF_SECONDS * 2 ** max(0, attempts - 1))


def _personal_ticket_name(user, def_id):
    definition = (
        LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.PURCHASE, item_key=f'{TICKET_DEF_PREFIX}{def_id}')
        .order_by('-at')
        .first()
    )
    meta = (definition.meta if definition else None) or {}
    return meta.get('name') or '', meta.get('description') or '', meta.get('price_copper') or 0


def _gym_ticket(def_id):
    from wger.companion_gym.models import GymTicketDefinition

    try:
        return GymTicketDefinition.objects.filter(id=def_id).first()
    except (ValueError, TypeError):
        return None


def _silver(copper, user):
    from .economy import effective_economy

    gym_id = getattr(getattr(user, 'userprofile', None), 'gym_id', None)
    silver = copper / effective_economy(gym_id)['currency']['copper_per_silver']
    return int(silver) if silver == int(silver) else round(silver, 2)


def build_payload(webhook: TicketWebhook, entry: LedgerEntry, delivery_id) -> dict:
    meta = entry.meta or {}
    if webhook.scope == TicketWebhook.Scope.GYM:
        definition = _gym_ticket(webhook.ticket_def_id)
        name, description, price = (definition.name, definition.description, definition.price_copper) if definition else ('', '', 0)
    else:
        name, description, price = _personal_ticket_name(entry.user, webhook.ticket_def_id)
    consumed_by = {'id': entry.user_id, 'username': entry.user.username}
    if meta.get('consumed_by'):
        consumed_by = {'id': meta['consumed_by'], 'username': meta.get('consumed_by_username', '')}
    return {
        'event': event_for(entry),
        'test': False,
        'delivery_id': str(delivery_id),
        'occurred_at': entry.at.isoformat(),
        'ticket': {
            'id': webhook.ticket_def_id,
            'scope': webhook.scope,
            'name': name,
            'description': description,
            'price_copper': price,
            'price_silver': _silver(price, entry.user),
        },
        'member': {'id': entry.user_id, 'username': entry.user.username},
        'consumed_by': consumed_by,
    }


EVENTS = ('ticket.consumed', 'ticket.purchased')


def event_for(entry: LedgerEntry):
    """'ticket.consumed' for a used copy, 'ticket.purchased' for a bought one (a trainer's free gift is not a purchase),
    else None."""
    if entry.kind == LedgerEntry.Kind.CONSUME:
        return 'ticket.consumed'
    if entry.kind == LedgerEntry.Kind.PURCHASE and 'gifted_by' not in (entry.meta or {}):
        return 'ticket.purchased'
    return None


def validate_events(value) -> list:
    if not isinstance(value, list) or not value or any(v not in EVENTS for v in value):
        raise ValueError('events_invalid')
    return [e for e in EVENTS if e in value]


def webhook_for_consume(entry: LedgerEntry):
    """The enabled webhook that applies to this consumption or purchase, or None. A personal webhook only fires for its
    owner's own tickets and a gym webhook only for members of its gym, so an id collision can never leak across them."""
    event = event_for(entry)
    if event is None or not entry.item_key.startswith(TICKET_COPY_PREFIX):
        return None
    webhook = TicketWebhook.objects.filter(
        ticket_def_id=entry.item_key[len(TICKET_COPY_PREFIX) :], enabled=True
    ).first()
    if webhook is None or event not in (webhook.events or ['ticket.consumed']):
        return None
    if webhook.scope == TicketWebhook.Scope.PERSONAL:
        return webhook if webhook.owner_id == entry.user_id else None
    member_gym = getattr(getattr(entry.user, 'userprofile', None), 'gym_id', None)
    return webhook if member_gym is not None and member_gym == webhook.gym_id else None


def queue_for_consume(entry: LedgerEntry):
    """Called inside the consume's transaction: creates the outbox row and, once that transaction commits, asks the
    worker to deliver it right away (the periodic sweep picks it up anyway if the worker is down)."""
    webhook = webhook_for_consume(entry)
    if webhook is None:
        return None
    now = timezone.now()
    delivery = WebhookDelivery(webhook=webhook, consume=entry, next_attempt_at=now, give_up_at=now + GIVE_UP_AFTER, payload={})
    delivery.payload = build_payload(webhook, entry, delivery.id)
    delivery.save()
    transaction.on_commit(lambda: _enqueue(delivery.id))
    return delivery


def _enqueue(delivery_id):
    if not settings.WGER_SETTINGS.get('USE_CELERY'):
        return
    from .tasks import deliver_webhook

    deliver_webhook.delay(str(delivery_id))


def flatten(payload: dict, prefix='') -> dict:
    flat = {}
    for key, value in payload.items():
        if isinstance(value, dict):
            flat.update(flatten(value, f'{prefix}{key}.'))
        else:
            flat[f'{prefix}{key}'] = value
    return flat


SAMPLE_PAYLOAD = {
    'event': 'ticket.consumed',
    'test': False,
    'delivery_id': '00000000-0000-0000-0000-000000000000',
    'occurred_at': '2026-01-01T12:00:00+00:00',
    'ticket': {
        'id': 'ticket-id',
        'scope': 'gym',
        'name': 'Free coffee',
        'description': 'One coffee',
        'price_copper': 2000,
        'price_silver': 20,
    },
    'member': {'id': 1, 'username': 'member'},
    'consumed_by': {'id': 1, 'username': 'member'},
}
VARIABLES = flatten(SAMPLE_PAYLOAD)


def default_template() -> str:
    """The body sent when no template is set, written out with its variables so it can be used as a starting point."""

    def placeholders(node, prefix=''):
        return {
            key: placeholders(value, f'{prefix}{key}.') if isinstance(value, dict) else '{{%s%s}}' % (prefix, key)
            for key, value in node.items()
        }

    text = json.dumps(placeholders(SAMPLE_PAYLOAD), indent=2)
    for name, value in VARIABLES.items():
        if isinstance(value, (bool, int, float)):
            text = text.replace('"{{%s}}"' % name, '{{%s}}' % name)
    return text


def render_template(template: str, payload: dict) -> bytes:
    """Substitutes {{variable}} with the delivery's values, escaped for a JSON string (numbers print as digits)."""
    values = flatten(payload)

    def sub(match):
        value = values.get(match.group(1), '')
        if isinstance(value, bool):
            return 'true' if value else 'false'
        return str(value) if isinstance(value, (int, float)) else json.dumps(str(value))[1:-1]

    return PLACEHOLDER.sub(sub, template).encode()


def validate_template(template: str) -> None:
    """Raises ValueError with a stable code: body_too_long, body_unknown_variable or body_invalid_json."""
    if len(template) > MAX_BODY_TEMPLATE:
        raise ValueError('body_too_long')
    if any(name not in VARIABLES for name in PLACEHOLDER.findall(template)):
        raise ValueError('body_unknown_variable')
    try:
        json.loads(render_template(template, SAMPLE_PAYLOAD))
    except ValueError:
        raise ValueError('body_invalid_json')


def validate_headers(headers) -> dict:
    """Returns the cleaned {name: value}; raises ValueError with header_invalid, header_reserved or header_too_many."""
    if not isinstance(headers, dict):
        raise ValueError('header_invalid')
    if len(headers) > MAX_HEADERS:
        raise ValueError('header_too_many')
    cleaned = {}
    for name, value in headers.items():
        name, value = str(name).strip(), str(value).strip()
        if not HEADER_NAME.match(name) or len(value) > MAX_HEADER_VALUE or any(c in value for c in '\r\n'):
            raise ValueError('header_invalid')
        if name.lower() in RESERVED_HEADERS or name.lower().startswith('x-companion-'):
            raise ValueError('header_reserved')
        cleaned[name] = value
    return cleaned


ALLOWED_SUCCESS_STATUSES = (200, 201, 202, 204, 301, 302, 303, 307, 308)


def validate_success_statuses(value) -> list:
    """Returns the cleaned sorted list; raises ValueError('success_statuses_invalid') unless it is a non-empty list of
    statuses from ALLOWED_SUCCESS_STATUSES."""
    if not isinstance(value, list) or not value:
        raise ValueError('success_statuses_invalid')
    try:
        cleaned = sorted({int(v) for v in value})
    except (TypeError, ValueError):
        raise ValueError('success_statuses_invalid')
    if any(v not in ALLOWED_SUCCESS_STATUSES for v in cleaned):
        raise ValueError('success_statuses_invalid')
    return cleaned


def is_success(webhook: TicketWebhook, status) -> bool:
    return status is not None and status in (webhook.success_statuses or [200])


def request_body(webhook: TicketWebhook, payload: dict) -> bytes:
    if webhook.body_template.strip():
        return render_template(webhook.body_template, payload)
    return json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()


def _post(webhook: TicketWebhook, delivery: WebhookDelivery):
    """(http status or None, error text). Only a status the webhook lists as a success (200 by default) counts as delivered."""
    try:
        validate_target(webhook.url)
    except BadTarget as err:
        return None, err.code
    body = request_body(webhook, delivery.payload)
    headers = {
        'Content-Type': 'application/json',
        'User-Agent': 'wger-companion-webhook/1',
        **webhook.headers,
        'X-Companion-Delivery': str(delivery.id),
        'X-Companion-Signature': sign(webhook.secret, body),
    }
    try:
        response = requests.post(webhook.url, data=body, headers=headers, timeout=REQUEST_TIMEOUT, allow_redirects=False)
    except requests.RequestException as err:
        return None, f'{type(err).__name__}'[:300]
    if is_success(webhook, response.status_code):
        return response.status_code, ''
    return response.status_code, f'http_{response.status_code}'


def send_test(webhook: TicketWebhook, owner, sender, event='ticket.consumed'):
    """One call with the webhook's saved settings and this ticket's real values, as if `sender` had just used (or bought)
    a copy for `owner`, with `test` true. Nothing is consumed or recorded and nothing is retried. Returns (http status or None, error text)."""
    from types import SimpleNamespace

    entry = LedgerEntry(user=owner, kind=LedgerEntry.Kind.CONSUME, at=timezone.now())
    if sender.id != owner.id:
        entry.meta = {'consumed_by': sender.id, 'consumed_by_username': sender.username}
    delivery_id = uuid.uuid4()
    payload = {**build_payload(webhook, entry, delivery_id), 'event': event, 'test': True}
    return _post(webhook, SimpleNamespace(id=delivery_id, payload=payload))


def attempt(delivery_id):
    """One delivery attempt. The row is claimed with a short lease first, so a sweep and an immediate task (or two
    workers) never post the same delivery twice at once. Returns the delivery, or None if there was nothing due."""
    now = timezone.now()
    with transaction.atomic():
        delivery = (
            WebhookDelivery.objects.select_for_update(skip_locked=True)
            .select_related('webhook')
            .filter(pk=delivery_id, state=WebhookDelivery.State.PENDING, next_attempt_at__lte=now)
            .first()
        )
        if delivery is None:
            return None
        delivery.next_attempt_at = now + LEASE
        delivery.save(update_fields=['next_attempt_at'])

    webhook = delivery.webhook
    if not webhook.enabled:
        status, error = None, 'webhook_disabled'
    else:
        status, error = _post(webhook, delivery)

    now = timezone.now()
    delivery.attempts += 1
    delivery.last_status = status
    delivery.last_error = error
    if webhook.enabled and not error and is_success(webhook, status):
        delivery.state = WebhookDelivery.State.DELIVERED
        delivery.delivered_at = now
    elif not webhook.enabled or now >= delivery.give_up_at:
        delivery.state = WebhookDelivery.State.FAILED
    else:
        delivery.next_attempt_at = now + timedelta(seconds=backoff_seconds(delivery.attempts))
    delivery.save()
    return delivery


def deliver_due(limit=SWEEP_LIMIT):
    due = list(
        WebhookDelivery.objects.filter(state=WebhookDelivery.State.PENDING, next_attempt_at__lte=timezone.now())
        .order_by('next_attempt_at')
        .values_list('id', flat=True)[:limit]
    )
    return [d for d in (attempt(delivery_id) for delivery_id in due) if d is not None]


def retry_now(delivery: WebhookDelivery) -> WebhookDelivery:
    """The owner's manual retry: a failed (or waiting) delivery is due immediately and gets another three days."""
    now = timezone.now()
    delivery.state = WebhookDelivery.State.PENDING
    delivery.next_attempt_at = now
    delivery.give_up_at = now + GIVE_UP_AFTER
    delivery.save()
    transaction.on_commit(lambda: _enqueue(delivery.id))
    return delivery
