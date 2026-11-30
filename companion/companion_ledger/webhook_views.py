# -*- coding: utf-8 -*-

# S-130 - configuring a ticket's webhook and watching its deliveries. A gym ticket's webhook belongs to gym staff, a
# personal ticket's to the member who defined it (and the trainers who manage that member); nobody else can see or change either (members of a gym only learn
# that a gym ticket has one, through the ticket list).
import uuid

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import webhooks
from .models import LedgerEntry, TicketWebhook, WebhookDelivery
from .views import _is_trainer

RECENT_DELIVERIES = 20


def _gym_definition(user, def_id):
    from wger.companion_gym.models import GymTicketDefinition

    gym_id = getattr(getattr(user, 'userprofile', None), 'gym_id', None)
    try:
        return GymTicketDefinition.objects.filter(id=uuid.UUID(def_id), gym_id=gym_id).first() if gym_id else None
    except ValueError:
        return None


def _owns_personal_ticket(user, def_id) -> bool:
    entries = LedgerEntry.objects.filter(user=user, item_key__in=[f'ticket_def:{def_id}', f'ticket_del:{def_id}'])
    if entries.filter(item_key=f'ticket_del:{def_id}').exists():
        return False
    return entries.filter(kind=LedgerEntry.Kind.PURCHASE, item_key=f'ticket_def:{def_id}').exists()


def _managed_member_owning(request, def_id):
    """The member whose personal ticket this is, when the requester is a trainer who manages them, else None."""
    if not _is_trainer(request.user):
        return None
    from django.http import Http404

    from wger.companion_gym.member_admin_views import _manageable

    owner_id = (
        LedgerEntry.objects.filter(kind=LedgerEntry.Kind.PURCHASE, item_key=f'ticket_def:{def_id}')
        .values_list('user_id', flat=True)
        .first()
    )
    if owner_id is None:
        return None
    try:
        member = _manageable(request, owner_id)
    except Http404:
        return None
    return member if member is not None and _owns_personal_ticket(member, def_id) else None


def _scope_for(request, def_id):
    """(scope | None, status code when refused, whose ticket it is). Gym staff configure gym tickets; a personal ticket
    is configured by its owner or by a trainer who manages that member; anything else looks like it does not exist."""
    user = request.user
    if _gym_definition(user, def_id) is not None:
        return (TicketWebhook.Scope.GYM, None, user) if _is_trainer(user) else (None, status.HTTP_403_FORBIDDEN, None)
    if _owns_personal_ticket(user, def_id):
        return TicketWebhook.Scope.PERSONAL, None, user
    member = _managed_member_owning(request, def_id)
    if member is not None:
        return TicketWebhook.Scope.PERSONAL, None, member
    return None, status.HTTP_404_NOT_FOUND, None


def _serialize_delivery(delivery):
    return {
        'id': str(delivery.id),
        'state': delivery.state,
        'attempts': delivery.attempts,
        'last_status': delivery.last_status,
        'last_error': delivery.last_error,
        'created_at': delivery.created_at,
        'next_attempt_at': delivery.next_attempt_at,
        'delivered_at': delivery.delivered_at,
    }


def _serialize(webhook):
    return {
        'configured': True,
        'ticket_def_id': webhook.ticket_def_id,
        'scope': webhook.scope,
        'url': webhook.url,
        'secret': webhook.secret,
        'enabled': webhook.enabled,
        'body_template': webhook.body_template,
        'headers': webhook.headers,
        'success_statuses': webhook.success_statuses or [200],
        'allowed_success_statuses': list(webhooks.ALLOWED_SUCCESS_STATUSES),
        'events': webhook.events or ['ticket.consumed'],
        'allowed_events': list(webhooks.EVENTS),
        'body_variables': webhooks.VARIABLES,
        'default_body_template': webhooks.default_template(),
        'private_targets_allowed': webhooks.allow_private_targets(),
        'deliveries': [_serialize_delivery(d) for d in webhook.deliveries.all()[:RECENT_DELIVERIES]],
    }


@api_view(['GET', 'PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
def ticket_webhook(request, def_id):
    scope, refused, owner = _scope_for(request, def_id)
    if scope is None:
        return Response(status=refused)
    webhook = TicketWebhook.objects.filter(ticket_def_id=def_id).first()
    if webhook is not None and webhook.scope != scope:
        return Response(status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        if webhook is None:
            return Response({'configured': False, 'private_targets_allowed': webhooks.allow_private_targets()})
        return Response(_serialize(webhook))

    if request.method == 'DELETE':
        if webhook is not None:
            webhook.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    url = str(request.data.get('url') or '').strip()
    if webhook is None and not url:
        return Response({'detail': 'url_required'}, status=status.HTTP_400_BAD_REQUEST)
    if url:
        if len(url) > 500:
            return Response({'detail': 'url_too_long'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            webhooks.validate_target(url)
        except webhooks.BadTarget as err:
            return Response({'detail': err.code}, status=status.HTTP_400_BAD_REQUEST)

    body_template = request.data.get('body_template')
    if body_template is not None:
        body_template = str(body_template).strip()
        try:
            if body_template:
                webhooks.validate_template(body_template)
        except ValueError as err:
            return Response({'detail': str(err)}, status=status.HTTP_400_BAD_REQUEST)

    headers = None
    if 'headers' in request.data:
        try:
            headers = webhooks.validate_headers(request.data['headers'])
        except ValueError as err:
            return Response({'detail': str(err)}, status=status.HTTP_400_BAD_REQUEST)

    success_statuses = None
    if 'success_statuses' in request.data:
        try:
            success_statuses = webhooks.validate_success_statuses(request.data['success_statuses'])
        except ValueError as err:
            return Response({'detail': str(err)}, status=status.HTTP_400_BAD_REQUEST)

    events = None
    if 'events' in request.data:
        try:
            events = webhooks.validate_events(request.data['events'])
        except ValueError as err:
            return Response({'detail': str(err)}, status=status.HTTP_400_BAD_REQUEST)

    if webhook is None:
        gym_id = request.user.userprofile.gym_id if scope == TicketWebhook.Scope.GYM else None
        webhook = TicketWebhook(
            ticket_def_id=def_id, scope=scope, owner=owner, gym_id=gym_id, url=url, secret=webhooks.new_secret()
        )
    elif url:
        webhook.url = url
    if headers is not None:
        webhook.headers = headers
    if body_template is not None:
        webhook.body_template = body_template
    if success_statuses is not None:
        webhook.success_statuses = success_statuses
    if events is not None:
        webhook.events = events
    if 'enabled' in request.data:
        webhook.enabled = bool(request.data['enabled'])
    if request.data.get('regenerate_secret'):
        webhook.secret = webhooks.new_secret()
    webhook.save()
    return Response(_serialize(webhook))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def ticket_webhook_test(request, def_id):
    """`{event}` (ticket.consumed by default, or ticket.purchased): sends one test call right away and answers with how the
    endpoint replied (`ok` uses the webhook's success list)."""
    scope, refused, owner = _scope_for(request, def_id)
    if scope is None:
        return Response(status=refused)
    webhook = TicketWebhook.objects.filter(ticket_def_id=def_id, scope=scope).first()
    if webhook is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    event = request.data.get('event', 'ticket.consumed')
    if event not in webhooks.EVENTS:
        return Response({'detail': 'events_invalid'}, status=status.HTTP_400_BAD_REQUEST)
    code, error = webhooks.send_test(webhook, owner, request.user, event)
    return Response({'ok': not error, 'status': code, 'error': error})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def webhook_delivery_retry(request, delivery_id):
    delivery = WebhookDelivery.objects.select_related('webhook').filter(pk=delivery_id).first()
    if delivery is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    scope, refused, _ = _scope_for(request, delivery.webhook.ticket_def_id)
    if scope is None or scope != delivery.webhook.scope:
        return Response(status=refused or status.HTTP_404_NOT_FOUND)
    return Response(_serialize_delivery(webhooks.retry_now(delivery)))
