# -*- coding: utf-8 -*-

# wger-companion S-7. Identity is always request.user; a trainer viewing a member goes through trainer-login-as first,
# so the member's own settings are what this reads (the SPA never PUTs while viewing a member).
import json

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import CompanionUserSettings

MAX_BYTES = 16 * 1024


def _payload(row):
    return {'data': row.data, 'updated_at': row.updated_at.isoformat()} if row else {'data': {}, 'updated_at': None}


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def user_settings(request):
    """GET the caller's settings. PUT replaces the top-level keys it carries and leaves the others alone, so two
    devices editing different groups do not clobber each other; the same key is last-write-wins."""
    row = CompanionUserSettings.objects.filter(user=request.user).first()
    if request.method == 'GET':
        return Response(_payload(row))

    incoming = request.data.get('data') if isinstance(request.data, dict) else None
    if not isinstance(incoming, dict):
        return Response({'detail': 'data must be an object'}, status=status.HTTP_400_BAD_REQUEST)
    merged = {**(row.data if row else {}), **incoming}
    if len(json.dumps(merged)) > MAX_BYTES:
        return Response({'detail': 'too_large'}, status=status.HTTP_400_BAD_REQUEST)

    row, _ = CompanionUserSettings.objects.update_or_create(user=request.user, defaults={'data': merged})
    return Response(_payload(row))
