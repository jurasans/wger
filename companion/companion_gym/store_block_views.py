# -*- coding: utf-8 -*-

# S-202 - a trainer switches individual store features off for one member; the member can read their own list. The
# purchase itself is refused in companion_ledger.views.ledger_purchase.
from django.db import transaction
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .member_admin_views import _audit, _manageable
from .models import MemberStoreBlock


def _blocked(user) -> list:
    return sorted(MemberStoreBlock.objects.filter(user=user).values_list('item_key', flat=True))


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def member_store_blocks(request, user_id):
    """GET the feature keys this member may not buy; PUT `{blocked: [...]}` replaces the list."""
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    if request.method == 'GET':
        return Response({'blocked': _blocked(member)})

    # Imported here: the ledger app imports this one's models, so a module-level import would be circular.
    from wger.companion_ledger.catalog import FEATURE_KEYS

    keys = request.data.get('blocked')
    if not isinstance(keys, list) or not all(isinstance(k, str) and k in FEATURE_KEYS for k in keys):
        return Response({'detail': 'bad_blocked'}, status=status.HTTP_400_BAD_REQUEST)
    wanted = set(keys)
    with transaction.atomic():
        MemberStoreBlock.objects.filter(user=member).exclude(item_key__in=wanted).delete()
        for key in wanted:
            MemberStoreBlock.objects.get_or_create(user=member, item_key=key)
        _audit(request, member.username, 'store_blocks', ','.join(sorted(wanted)))
    return Response({'blocked': _blocked(member)})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_store_blocks(request):
    return Response({'blocked': _blocked(request.user)})
