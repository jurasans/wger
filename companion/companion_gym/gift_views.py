# -*- coding: utf-8 -*-

# S-138 - a trainer gives one member a feature unlock or a personal ticket (plus free copies of it). Every gift is an
# ordinary zero-cost purchase on the member's own ledger, flagged in its meta with who gave it, so entitlements, the
# Store, holdings and the coins-spent totals treat it like any other row. Only a gifted unlock can be taken back.
import uuid

from django.db import transaction
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .member_admin_views import _audit, _manageable

MAX_COPIES_PER_GIFT = 20
MAX_TICKET_NAME = 40
REVOKE_NAMESPACE = uuid.UUID('2b8e6f0a-4d1c-4f7e-9a3b-6c5d8e7f1a20')


def _ledger():
    # Imported here: the ledger app imports this one's models, so a module-level import would be circular.
    from wger.companion_ledger import catalog, entitlements, models, views

    return catalog, entitlements, models, views


def _giver(request) -> dict:
    return {'gifted_by': request.user.id, 'gifted_by_name': request.user.get_full_name() or request.user.username}


def _uuid(raw):
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _ticket_defs(member):
    """{def_id: {name, price_copper, gifted}} of the member's live personal tickets, latest definition wins."""
    catalog, _, models, _ = _ledger()
    rows = models.LedgerEntry.objects.filter(user=member, kind=models.LedgerEntry.Kind.PURCHASE)
    deleted = {
        key[len(catalog.TICKET_DEL_PREFIX) :]
        for key in rows.filter(item_key__startswith=catalog.TICKET_DEL_PREFIX).values_list('item_key', flat=True)
    }
    defs = {}
    for entry in rows.filter(item_key__startswith=catalog.TICKET_DEF_PREFIX).order_by('at'):
        def_id = entry.item_key[len(catalog.TICKET_DEF_PREFIX) :]
        meta = entry.meta or {}
        if def_id in deleted or not isinstance(meta.get('name'), str) or not isinstance(meta.get('price_copper'), int):
            continue
        defs[def_id] = {'name': meta['name'], 'price_copper': meta['price_copper'], 'gifted': 'gifted_by' in meta}
    return defs


def _held_copies(member, def_ids):
    catalog, _, models, _ = _ledger()
    held = {}
    for def_id in def_ids:
        key = f'{catalog.TICKET_COPY_PREFIX}{def_id}'
        entries = models.LedgerEntry.objects.filter(user=member, item_key=key)
        bought = entries.filter(kind=models.LedgerEntry.Kind.PURCHASE).count()
        used = entries.filter(kind=models.LedgerEntry.Kind.CONSUME).count()
        held[def_id] = max(0, bought - used)
    return held


def _gifts_state(member):
    _, entitlements, models, _ = _ledger()
    owned = entitlements.entitlements_for(member)
    purchases = {
        str(e.id): e.meta or {}
        for e in models.LedgerEntry.objects.filter(id__in=[o['purchase'] for o in owned.values()])
    }
    features = {
        key: {'purchase': o['purchase'], 'gifted_by_name': purchases.get(o['purchase'], {}).get('gifted_by_name')}
        for key, o in owned.items()
    }
    defs = _ticket_defs(member)
    held = _held_copies(member, defs)
    tickets = [{'id': def_id, **d, 'copies': held[def_id]} for def_id, d in defs.items()]
    return {'features': features, 'tickets': tickets}


def _give_copies(request, member, def_id, name, count, seed):
    """`count` free copies, each with an id derived from the request's id, so a retried gift never doubles them."""
    catalog, _, models, views = _ledger()
    for n in range(count):
        entry_id = uuid.uuid5(seed, f'copy-{n}')
        views._create_or_replay(
            entry_id,
            member,
            models.LedgerEntry.Kind.PURCHASE,
            f'{catalog.TICKET_COPY_PREFIX}{def_id}',
            0,
            {'name': name, **_giver(request)},
        )


def _copies(raw):
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and 0 <= raw <= MAX_COPIES_PER_GIFT else None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def member_gifts(request, user_id):
    """What the member owns (and which of it was gifted) and their personal tickets with copies held."""
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    return Response(_gifts_state(member))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def member_gift_unlock(request, user_id):
    """`{id, item_key}`: unlock a feature for free. Idempotent by `id`; refused when the member already owns it."""
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    catalog, entitlements, models, views = _ledger()
    entry_id = _uuid(request.data.get('id'))
    item_key = request.data.get('item_key')
    if entry_id is None or item_key not in catalog.FEATURE_KEYS:
        return Response(status=status.HTTP_400_BAD_REQUEST)
    replay = views._replay(entry_id, member, models.LedgerEntry.Kind.PURCHASE, item_key)
    if replay:
        return Response(_gifts_state(member)) if replay.status_code == 200 else replay
    if item_key in entitlements.entitlements_for(member):
        return Response({'detail': 'already_owned'}, status=status.HTTP_409_CONFLICT)
    views._create_or_replay(entry_id, member, models.LedgerEntry.Kind.PURCHASE, item_key, 0, _giver(request))
    _audit(request, member.username, 'gift_unlock', item_key)
    return Response(_gifts_state(member))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def member_gift_revoke(request, user_id):
    """`{purchase_id}`: take back a gifted unlock (a zero refund, so entitlements drop it). A paid purchase is never
    revocable. The refund's id derives from the purchase, so a retry answers with the same row."""
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    catalog, _, models, views = _ledger()
    purchase_id = _uuid(request.data.get('purchase_id'))
    purchase = (
        models.LedgerEntry.objects.filter(id=purchase_id, user=member, kind=models.LedgerEntry.Kind.PURCHASE).first()
        if purchase_id
        else None
    )
    if purchase is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    if purchase.item_key not in catalog.FEATURE_KEYS or 'gifted_by' not in (purchase.meta or {}):
        return Response({'detail': 'not_a_gift'}, status=status.HTTP_409_CONFLICT)
    refund_id = uuid.uuid5(REVOKE_NAMESPACE, f'revoke-{purchase.id}')
    if views._replay(refund_id, member, models.LedgerEntry.Kind.REFUND, purchase.item_key) is None:
        views._create_or_replay(
            refund_id,
            member,
            models.LedgerEntry.Kind.REFUND,
            purchase.item_key,
            0,
            {'refund_of': str(purchase.id), 'revoked_by': request.user.id},
        )
        _audit(request, member.username, 'gift_revoke', purchase.item_key)
    return Response(_gifts_state(member))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def member_gift_ticket(request, user_id):
    """`{id, name, price_copper, copies}`: define a personal ticket for the member (the same name, price and count
    rules as their own, but not gated on the Ticket creator unlock) and give `copies` free copies of it. `id` is the
    new definition's id and the idempotency key."""
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    catalog, _, models, views = _ledger()
    from wger.companion_ledger.economy import effective_economy

    def_id = _uuid(request.data.get('id'))
    name = request.data.get('name')
    price = request.data.get('price_copper')
    copies = _copies(request.data.get('copies', 0))
    if def_id is None or copies is None or not isinstance(name, str) or not 0 < len(name.strip()) <= MAX_TICKET_NAME:
        return Response(status=status.HTTP_400_BAD_REQUEST)
    shop = effective_economy(getattr(member.userprofile, 'gym_id', None))['shop']
    if not isinstance(price, int) or isinstance(price, bool) or not shop['ticket_price_min'] <= price <= shop['ticket_price_max']:
        return Response({'detail': 'ticket_price_out_of_range'}, status=status.HTTP_400_BAD_REQUEST)
    item_key = f'{catalog.TICKET_DEF_PREFIX}{def_id}'
    name = name.strip()
    with transaction.atomic():
        fresh = views._replay(def_id, member, models.LedgerEntry.Kind.PURCHASE, item_key) is None
        if fresh and len(_ticket_defs(member)) >= shop['ticket_max_defined']:
            return Response({'detail': 'ticket_cap'}, status=status.HTTP_409_CONFLICT)
        views._create_or_replay(
            def_id, member, models.LedgerEntry.Kind.PURCHASE, item_key, 0, {'name': name, 'price_copper': price, **_giver(request)}
        )
        _give_copies(request, member, str(def_id), name, copies, def_id)
    if fresh:
        _audit(request, member.username, 'gift_ticket', f'{name} x{copies}')
    return Response(_gifts_state(member))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def member_gift_copies(request, user_id):
    """`{id, def_id, copies}`: free copies of one of the member's existing personal tickets. `id` seeds the copies'
    ids, so a retried request gives them once."""
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    seed = _uuid(request.data.get('id'))
    def_id = request.data.get('def_id')
    copies = _copies(request.data.get('copies'))
    if seed is None or not copies or not isinstance(def_id, str):
        return Response(status=status.HTTP_400_BAD_REQUEST)
    definition = _ticket_defs(member).get(def_id)
    if definition is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    with transaction.atomic():
        _give_copies(request, member, def_id, definition['name'], copies, seed)
    _audit(request, member.username, 'gift_copies', f"{definition['name']} x{copies}")
    return Response(_gifts_state(member))
