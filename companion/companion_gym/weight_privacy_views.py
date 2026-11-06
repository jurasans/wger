# -*- coding: utf-8 -*-

# S-203 - a trainer hides a member's body weight from the member's own screens. The flag is read by the companion app
# only; it does not filter wger's own weightentry API.
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .member_admin_views import _audit, _manageable
from .models import MemberWeightHidden
from .views import _gym_id, _is_trainer


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def gym_weight_hidden(request):
    """User ids of this gym's members whose weight is hidden from them."""
    gym_id = _gym_id(request)
    if not gym_id or not _is_trainer(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    ids = MemberWeightHidden.objects.filter(user__userprofile__gym_id=gym_id).values_list('user_id', flat=True)
    return Response({'hidden': sorted(ids)})


@api_view(['PUT'])
@permission_classes([IsAuthenticated])
def member_weight_hidden(request, user_id):
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    hidden = request.data.get('hidden')
    if not isinstance(hidden, bool):
        return Response({'detail': 'bad_hidden'}, status=status.HTTP_400_BAD_REQUEST)
    if hidden:
        MemberWeightHidden.objects.get_or_create(user=member)
    else:
        MemberWeightHidden.objects.filter(user=member).delete()
    _audit(request, member.username, 'weight_hidden', 'on' if hidden else 'off')
    return Response({'hidden': hidden})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_weight_hidden(request):
    return Response({'hidden': MemberWeightHidden.objects.filter(user=request.user).exists()})
