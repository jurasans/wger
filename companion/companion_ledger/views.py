# -*- coding: utf-8 -*-

# wger-companion S-15/S-16. Mirrors companion_api.py's own style (plain
# @api_view function views, no DRF viewsets/routers) - identity is always
# request.user, resolved server-side from the authenticated JWT, never
# trusted from the request body. That's also what makes "server validates
# balance server-side" actually true rather than just documented (S-16 A2).
#
# A trainer acting on a member's behalf must go through trainer-login-as
# first, same as every other on-behalf-of write in this app
# (trainerSlice.ts's selectMember()) - request.user is then genuinely the
# member, so the views above need no separate on-behalf-of branch at all.
# The one exception is the gym-scoped trainer pair at the bottom (S-24):
# reading every member's unconsumed trainer-consumable items, and consuming
# one, without minting a token per member.
import hashlib
import json
import uuid

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.db.models import Count, Sum
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.pagination import LimitOffsetPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.companion_gym.models import MemberStoreBlock
from wger.companion_push import service as push_service
from wger.gym.models import Gym

from . import entitlements, freezes
from .accrual import lifetime_copper
from .catalog import Rejection, price_of
from .economy import DEFAULTS, OPTIONS, effective_economy, store_active
from .models import EarnedSession, LedgerEntry
from .serializers import LedgerEntrySerializer


# Items the shop no longer sells; only their purchases may be refunded.
RETIRED_ITEM_KEYS = frozenset({'streak_freeze', 'checkin_items_unlock'})
REFUND_NAMESPACE = uuid.UUID('6f1d0c1e-5b7a-4c63-9a52-3c1f0a9d7e21')


def _sum_cost(user, kind) -> int:
    return LedgerEntry.objects.filter(user=user, kind=kind).aggregate(total=Sum('cost_copper'))['total'] or 0


def _spent_copper(user) -> int:
    return _sum_cost(user, LedgerEntry.Kind.PURCHASE) - _sum_cost(user, LedgerEntry.Kind.REFUND)


def _replay(entry_id, user, kind, item_key):
    """The stored result for an already-used idempotency key, or None if the key is fresh. A key reused for a different
    kind/item is a client bug, not a retry - refused rather than silently answered with an unrelated row."""
    existing = LedgerEntry.objects.filter(id=entry_id).first()
    if existing is None:
        return None
    if existing.user_id != user.id:
        return Response(status=status.HTTP_403_FORBIDDEN)
    if existing.kind != kind or existing.item_key != item_key:
        return Response({'detail': 'id_conflict'}, status=status.HTTP_409_CONFLICT)
    return Response(LedgerEntrySerializer(existing).data)


def _create_or_replay(entry_id, user, kind, item_key, cost_copper, meta):
    """Two concurrent retries can both pass the fresh-key check; the primary key makes the loser fail, and it then
    answers from the winner's row instead of surfacing a 500."""
    try:
        with transaction.atomic():
            entry = LedgerEntry.objects.create(
                id=entry_id, user=user, kind=kind, item_key=item_key, cost_copper=cost_copper, meta=meta
            )
    except IntegrityError:
        return _replay(entry_id, user, kind, item_key) or Response(status=status.HTTP_409_CONFLICT)
    return Response(LedgerEntrySerializer(entry).data)


def _meta(request):
    meta = request.data.get('meta')
    return meta if isinstance(meta, dict) else None


def _parse_entry_id(raw):
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def ledger_purchase(request):
    """Idempotent by `id` (client-generated) - insert-or-return-existing, never a second row for a retried request.
    The server decides everything that matters (S-100): the price comes from the economy sheet plus this gym's
    overrides, and the balance is the user's server-accrued lifetime earnings minus what this table already holds as
    spent. A `lifetime_copper` or a cost the client sends is never trusted - a cost that differs from the server's
    price is refused, not honoured."""
    entry_id = _parse_entry_id(request.data.get('id'))
    item_key = request.data.get('item_key')
    cost_copper = request.data.get('cost_copper')
    if entry_id is None or not item_key or cost_copper is None:
        return Response(status=status.HTTP_400_BAD_REQUEST)

    replay = _replay(entry_id, request.user, LedgerEntry.Kind.PURCHASE, item_key)
    if replay:
        return replay

    try:
        cost_copper = int(cost_copper)
    except (TypeError, ValueError):
        return Response(status=status.HTTP_400_BAD_REQUEST)

    gym_id = getattr(getattr(request.user, 'userprofile', None), 'gym_id', None)
    economy = effective_economy(gym_id)
    if not store_active(economy):
        return Response({'detail': 'store_disabled'}, status=status.HTTP_403_FORBIDDEN)
    if MemberStoreBlock.objects.filter(user=request.user, item_key=item_key).exists():
        return Response({'detail': 'blocked_by_trainer'}, status=status.HTTP_403_FORBIDDEN)

    with transaction.atomic():
        # Serializes this user's purchases so two concurrent ones cannot both pass the balance check.
        User.objects.select_for_update().get(pk=request.user.pk)
        try:
            price = price_of(request.user, item_key, _meta(request), economy)
        except Rejection as rejection:
            return Response({'detail': rejection.detail}, status=rejection.status_code)
        if cost_copper != price:
            return Response({'detail': 'price_mismatch', 'price_copper': price}, status=status.HTTP_409_CONFLICT)
        if price > 0 and lifetime_copper(request.user) - _spent_copper(request.user) < price:
            return Response({'detail': 'insufficient_balance'}, status=status.HTTP_402_PAYMENT_REQUIRED)
        return _create_or_replay(entry_id, request.user, LedgerEntry.Kind.PURCHASE, item_key, price, _meta(request))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def ledger_consume(request):
    """Same idempotent-by-id shape as purchase. No balance check - consuming
    an already-owned item doesn't spend coins again. Full redemption
    semantics (matching against an unconsumed purchase) are S-24/S-25's to
    build when their trainer-consume UI lands; only the `kind` distinction
    needs to exist today."""
    entry_id = _parse_entry_id(request.data.get('id'))
    item_key = request.data.get('item_key')
    if entry_id is None or not item_key:
        return Response(status=status.HTTP_400_BAD_REQUEST)

    if item_key == freezes.KEY:
        # A freeze is used up by the server when it bridges a gap (S-134), never by hand.
        return Response({'detail': 'not_consumable_by_hand'}, status=status.HTTP_400_BAD_REQUEST)
    replay = _replay(entry_id, request.user, LedgerEntry.Kind.CONSUME, item_key)
    if replay:
        return replay
    return _create_or_replay(entry_id, request.user, LedgerEntry.Kind.CONSUME, item_key, 0, _meta(request))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def ledger_refund(request):
    """Credits back exactly one purchase of a retired item. The refund's id is derived from the purchase id, so it
    is one-per-purchase and a retry (or a second device) gets the original row back instead of a second credit."""
    purchase_id = _parse_entry_id(request.data.get('purchase_id'))
    if purchase_id is None:
        return Response(status=status.HTTP_400_BAD_REQUEST)

    purchase = LedgerEntry.objects.filter(id=purchase_id, kind=LedgerEntry.Kind.PURCHASE).first()
    if purchase is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    if purchase.user_id != request.user.id:
        return Response(status=status.HTTP_403_FORBIDDEN)
    if purchase.item_key not in RETIRED_ITEM_KEYS:
        return Response({'detail': 'not_refundable'}, status=status.HTTP_409_CONFLICT)

    refund_id = uuid.uuid5(REFUND_NAMESPACE, f'refund-{purchase.id}')
    replay = _replay(refund_id, request.user, LedgerEntry.Kind.REFUND, purchase.item_key)
    if replay:
        return replay
    return _create_or_replay(
        refund_id,
        request.user,
        LedgerEntry.Kind.REFUND,
        purchase.item_key,
        purchase.cost_copper,
        {'refund_of': str(purchase.id)},
    )


@api_view()
@permission_classes([IsAuthenticated])
def ledger_balance(request):
    spent = _spent_copper(request.user)
    lifetime = lifetime_copper(request.user)
    return Response({'spent_copper': spent, 'lifetime_copper': lifetime, 'balance_copper': lifetime - spent})


@api_view()
@permission_classes([IsAuthenticated])
def ledger_inventory(request):
    entries = LedgerEntry.objects.filter(user=request.user).order_by('-at')
    paginator = LimitOffsetPagination()
    page = paginator.paginate_queryset(entries, request)
    return paginator.get_paginated_response(LedgerEntrySerializer(page, many=True).data)


@api_view()
@permission_classes([IsAuthenticated])
def ledger_earned_sessions(request):
    rows = EarnedSession.objects.filter(user=request.user)
    since = request.query_params.get('since')
    if since:
        rows = rows.filter(session_date__gte=since)
    return Response(
        [
            {
                'session': r.session_id,
                'session_date': r.session_date,
                'copper': r.copper,
                'lines': r.lines,
                'streak_length': r.streak_length,
            }
            for r in rows.order_by('-session_date', '-session_id')
        ]
    )


def _is_trainer(user) -> bool:
    return any(user.has_perm(p) for p in ('gym.gym_trainer', 'gym.manage_gym', 'gym.manage_gyms'))


def _unconsumed_trainer_items(users):
    """{user_id: [{item_key, name, remaining, since}]} for trainer-consumable holdings (purchases whose meta carries
    `trainer_consumable: true`) not yet matched by a consume of the same item_key. Consumes match oldest purchases
    first, so `since` is when the oldest still-unconsumed copy was bought."""
    purchases = {}
    for e in LedgerEntry.objects.filter(
        user__in=users, kind=LedgerEntry.Kind.PURCHASE, meta__trainer_consumable=True
    ).order_by('at'):
        purchases.setdefault((e.user_id, e.item_key), []).append(e)
    consumed = {
        (row['user'], row['item_key']): row['n']
        for row in LedgerEntry.objects.filter(
            user__in=users, kind=LedgerEntry.Kind.CONSUME, item_key__in={k for _, k in purchases}
        )
        .values('user', 'item_key')
        .annotate(n=Count('id'))
    }
    result = {}
    for (user_id, item_key), bought in purchases.items():
        unconsumed = bought[consumed.get((user_id, item_key), 0) :]
        if not unconsumed:
            continue
        result.setdefault(user_id, []).append(
            {
                'item_key': item_key,
                'name': (bought[-1].meta or {}).get('name') or '',
                'remaining': len(unconsumed),
                'since': unconsumed[0].at,
            }
        )
    return result


@api_view()
@permission_classes([IsAuthenticated])
def ledger_gym_consumables(request):
    """S-24: every member of the requesting trainer's gym who holds an unconsumed trainer-consumable item. Derived
    purely from the ledger on each call - no seen/unseen state, so the Admin dot and the roster both just read this."""
    if not _is_trainer(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    gym_id = request.user.userprofile.gym_id
    if not gym_id:
        return Response({'members': []})

    members = {u.id: u for u in Gym.objects.get_members(gym_id)}
    held = _unconsumed_trainer_items(list(members))
    rows = [
        {'id': uid, 'username': members[uid].username, 'full_name': members[uid].get_full_name(), 'items': items}
        for uid, items in held.items()
    ]
    rows.sort(key=lambda r: min(i['since'] for i in r['items']))
    return Response({'members': rows})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def ledger_gym_consume(request):
    """S-24: a trainer consumes one copy of a member's trainer-consumable item. The consume is recorded on the
    member's own ledger (so their inventory reflects it everywhere) with who did it in `meta`; `at` is when. Idempotent
    by client-generated `id`, like the member's own consume."""
    if not _is_trainer(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    entry_id = _parse_entry_id(request.data.get('id'))
    item_key = request.data.get('item_key')
    member_id = request.data.get('member_id')
    if entry_id is None or not item_key or member_id is None:
        return Response(status=status.HTTP_400_BAD_REQUEST)

    gym_id = request.user.userprofile.gym_id
    member = Gym.objects.get_members(gym_id).filter(pk=member_id).first() if gym_id else None
    if member is None:
        return Response(status=status.HTTP_404_NOT_FOUND)

    replay = _replay(entry_id, member, LedgerEntry.Kind.CONSUME, item_key)
    if replay:
        return replay

    with transaction.atomic():
        # Serialises concurrent trainers on the same member so the last copy can't be consumed twice.
        User.objects.select_for_update().get(pk=member.pk)
        held = _unconsumed_trainer_items([member.pk]).get(member.pk, [])
        if not any(i['item_key'] == item_key for i in held):
            return Response({'detail': 'nothing_to_consume'}, status=status.HTTP_409_CONFLICT)
        meta = {
            'trainer_consumable': True,
            'consumed_by': request.user.id,
            'consumed_by_username': request.user.username,
        }
        response = _create_or_replay(entry_id, member, LedgerEntry.Kind.CONSUME, item_key, 0, meta)
        if response.status_code == status.HTTP_200_OK:
            item_name = next((i['name'] for i in held if i['item_key'] == item_key and i['name']), item_key)
            title, body = push_service.message_for(member, 'ticket_redeemed', item=item_name)
            push_service.notify_later(member, 'ticket_redeemed', title, body, '/go/store?tab=inventory', 'ticket_redeemed')
        return response


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def economy_sheet(request):
    """The app-wide economy defaults the SPA downloads at startup and caches for a day; a gym's overrides come
    separately from gym/economy/. The sheet only changes on deploy, so a revalidation that still matches is a bodiless
    304 and the browser serves its cached copy."""
    headers = {'ETag': _ECONOMY_ETAG, 'Cache-Control': 'private, no-cache'}
    if _ECONOMY_ETAG in [t.strip() for t in request.headers.get('If-None-Match', '').split(',')]:
        return Response(status=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response({'defaults': DEFAULTS, 'options': OPTIONS}, headers=headers)


_ECONOMY_ETAG = '"%s"' % hashlib.sha256(json.dumps({'defaults': DEFAULTS, 'options': OPTIONS}, sort_keys=True).encode()).hexdigest()[:16]


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def ledger_entitlements(request):
    """Which features the caller owns and what granted each (S-126), from purchases and refunds."""
    return Response({'owned': entitlements.entitlements_for(request.user)})
