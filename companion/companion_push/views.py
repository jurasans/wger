# -*- coding: utf-8 -*-

# wger-companion S-141. Identity is always request.user, like the other companion apps.
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import service
from .models import KINDS, PushGymSwitch, PushSubscription


def _is_manager(user) -> bool:
    return user.has_perm('gym.manage_gym') or user.has_perm('gym.manage_gyms')


def _config(user) -> dict:
    pref = service.preference_for(user)
    return {
        'enabled': service.vapid_public() is not None,
        'public_key': service.vapid_public(),
        'kinds': {kind: bool(pref.kinds.get(kind, True)) for kind in KINDS},
        'quiet_start': pref.quiet_start,
        'quiet_end': pref.quiet_end,
        'gym_enabled': service.gym_allows(user),
        'devices': PushSubscription.objects.filter(user=user).count(),
    }


def _hour(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 23:
        raise ValueError('hour')
    return value


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def push_config(request):
    return Response(_config(request.user))


@api_view(['PUT'])
@permission_classes([IsAuthenticated])
def push_preferences(request):
    data = request.data if isinstance(request.data, dict) else {}
    pref = service.preference_for(request.user)
    kinds = data.get('kinds')
    if kinds is not None:
        if not isinstance(kinds, dict) or any(k not in KINDS or not isinstance(v, bool) for k, v in kinds.items()):
            return Response({'detail': 'bad_kinds'}, status=status.HTTP_400_BAD_REQUEST)
        pref.kinds = {**pref.kinds, **kinds}
    try:
        if 'quiet_start' in data:
            pref.quiet_start = _hour(data['quiet_start'])
        if 'quiet_end' in data:
            pref.quiet_end = _hour(data['quiet_end'])
    except ValueError:
        return Response({'detail': 'bad_hour'}, status=status.HTTP_400_BAD_REQUEST)
    pref.save()
    return Response(_config(request.user))


@api_view(['POST', 'DELETE'])
@permission_classes([IsAuthenticated])
def push_subscription(request):
    data = request.data if isinstance(request.data, dict) else {}
    endpoint = data.get('endpoint')
    if not isinstance(endpoint, str) or not endpoint.startswith('https://') or len(endpoint) > 2000:
        return Response({'detail': 'bad_endpoint'}, status=status.HTTP_400_BAD_REQUEST)
    if request.method == 'DELETE':
        PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
        return Response(_config(request.user))

    keys = data.get('keys') if isinstance(data.get('keys'), dict) else {}
    p256dh, auth = keys.get('p256dh'), keys.get('auth')
    if not isinstance(p256dh, str) or not isinstance(auth, str) or not p256dh or not auth:
        return Response({'detail': 'bad_keys'}, status=status.HTTP_400_BAD_REQUEST)
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={'user': request.user, 'p256dh': p256dh[:200], 'auth': auth[:100], 'user_agent': request.headers.get('User-Agent', '')[:300]},
    )
    return Response(_config(request.user), status=status.HTTP_201_CREATED)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def push_test(request):
    sent = service.notify(request.user, 'test', request.data.get('title') or 'Test', request.data.get('body') or '', '/', 'test', bypass_prefs=True)
    return Response({'sent': sent})


@api_view(['GET', 'PUT'])
@permission_classes([IsAuthenticated])
def push_gym(request):
    gym_id = getattr(getattr(request.user, 'userprofile', None), 'gym_id', None)
    if gym_id is None or not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    if request.method == 'PUT':
        enabled = request.data.get('enabled') if isinstance(request.data, dict) else None
        if not isinstance(enabled, bool):
            return Response({'detail': 'bad_enabled'}, status=status.HTTP_400_BAD_REQUEST)
        PushGymSwitch.objects.update_or_create(gym_id=gym_id, defaults={'enabled': enabled})
    row = PushGymSwitch.objects.filter(gym_id=gym_id).first()
    return Response({'enabled': row.enabled if row else True})
