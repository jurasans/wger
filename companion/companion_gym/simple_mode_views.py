# -*- coding: utf-8 -*-

# A trainer switches a member's app to simple mode. The flag is read by the companion app only.
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .member_admin_views import _audit, _manageable
from .models import MemberSimpleMode
from .views import _gym_id, _is_trainer


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def gym_simple_mode(request):
    """User ids of this gym's members whose app is in simple mode."""
    gym_id = _gym_id(request)
    if not gym_id or not _is_trainer(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    ids = MemberSimpleMode.objects.filter(user__userprofile__gym_id=gym_id).values_list('user_id', flat=True)
    return Response({'simple': sorted(ids)})


@api_view(['PUT'])
@permission_classes([IsAuthenticated])
def member_simple_mode(request, user_id):
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    simple = request.data.get('simple')
    if not isinstance(simple, bool):
        return Response({'detail': 'bad_simple'}, status=status.HTTP_400_BAD_REQUEST)
    if simple:
        MemberSimpleMode.objects.get_or_create(user=member)
    else:
        MemberSimpleMode.objects.filter(user=member).delete()
    _audit(request, member.username, 'simple_mode', 'on' if simple else 'off')
    return Response({'simple': simple})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_simple_mode(request):
    return Response({'simple': MemberSimpleMode.objects.filter(user=request.user).exists()})
