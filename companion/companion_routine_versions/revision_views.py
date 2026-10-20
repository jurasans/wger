# -*- coding: utf-8 -*-

# S-135 - the tiny endpoint a member's open session polls to learn the routine was changed elsewhere. Readable by the
# routine's owner and by a trainer who coaches the owner (the same scoping as the routine-version history).
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.manager.models import Routine

from .models import RoutineRevision
from .views import _may_coach


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def revision(request):
    try:
        routine_id = int(request.query_params.get('routine', ''))
    except ValueError:
        return Response({'detail': 'routine is required'}, status=status.HTTP_400_BAD_REQUEST)
    owner = Routine.objects.filter(pk=routine_id).select_related('user').first()
    if owner is None or not (owner.user_id == request.user.id or _may_coach(request.user, owner.user)):
        return Response(status=status.HTTP_404_NOT_FOUND)

    number = RoutineRevision.objects.filter(routine_id=routine_id).values_list('number', flat=True).first() or 0
    etag = f'W/"{routine_id}-{number}"'
    headers = {'ETag': etag, 'Cache-Control': 'no-cache'}
    if etag in [t.strip() for t in request.headers.get('If-None-Match', '').split(',')]:
        return Response(status=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response({'routine': routine_id, 'revision': number}, headers=headers)
