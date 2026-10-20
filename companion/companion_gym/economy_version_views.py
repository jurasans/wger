# -*- coding: utf-8 -*-

# S-137 - a gym manager's drafts of the economy settings, publishing one to the live economy, and recomputing every
# member's earnings from the live economy. Manager-only, scoped to the manager's own gym.
import math

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.companion_ledger.economy import DEFAULTS, OPTIONS
from wger.core.models import UserProfile

from .models import GymEconomyOverride, GymEconomyVersion
from .views import _gym_id, _is_manager

MAX_VERSIONS = 50
MAX_NAME_LENGTH = 100


class Invalid(Exception):
    pass


def _clean_value(section, key, raw):
    default = DEFAULTS[section][key]
    if isinstance(default, bool):
        text = str(raw).lower()
        if text not in ('true', 'false'):
            raise Invalid(f'{section}.{key} must be true or false')
        return text
    if isinstance(default, (int, float)):
        try:
            number = float(raw)
        except (TypeError, ValueError):
            raise Invalid(f'{section}.{key} must be a number')
        if not math.isfinite(number) or number < 0:
            raise Invalid(f'{section}.{key} must be zero or more')
        return str(int(number)) if number.is_integer() else str(number)
    options = OPTIONS.get(section, {}).get(key)
    if options is not None and raw not in options:
        raise Invalid(f'{section}.{key} must be one of {", ".join(options)}')
    return str(raw)


def _clean_values(raw):
    if not isinstance(raw, dict):
        raise Invalid('values must be an object')
    cleaned = {}
    for dotted, value in raw.items():
        section, _, key = str(dotted).partition('.')
        if section not in DEFAULTS or key not in DEFAULTS[section]:
            raise Invalid(f'unknown setting {dotted}')
        cleaned[f'{section}.{key}'] = _clean_value(section, key, value)
    return cleaned


def _clean_name(raw):
    name = str(raw or '').strip()
    if not name or len(name) > MAX_NAME_LENGTH:
        raise Invalid(f'name must be 1-{MAX_NAME_LENGTH} characters')
    return name


def _live_values(gym_id):
    return {f'{row.section}.{row.key}': row.value for row in GymEconomyOverride.objects.filter(gym_id=gym_id)}


def _serialize(version, live):
    return {
        'id': str(version.id),
        'name': version.name,
        'values': version.values,
        'created_at': version.created_at,
        'updated_at': version.updated_at,
        'published_at': version.published_at,
        'is_live': version.values == live,
    }


def _version_or_none(gym_id, version_id):
    return GymEconomyVersion.objects.filter(gym_id=gym_id, id=version_id).first()


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def economy_versions(request):
    gym_id = _gym_id(request)
    if not gym_id or not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    live = _live_values(gym_id)

    if request.method == 'GET':
        versions = GymEconomyVersion.objects.filter(gym_id=gym_id)
        return Response({'live': live, 'versions': [_serialize(v, live) for v in versions]})

    if GymEconomyVersion.objects.filter(gym_id=gym_id).count() >= MAX_VERSIONS:
        return Response({'detail': 'version_limit'}, status=status.HTTP_409_CONFLICT)
    try:
        name = _clean_name(request.data.get('name'))
        source = request.data.get('from_version')
        if source:
            origin = _version_or_none(gym_id, source)
            if origin is None:
                return Response(status=status.HTTP_404_NOT_FOUND)
            values = dict(origin.values)
        elif request.data.get('from_live'):
            values = live
        else:
            values = _clean_values(request.data.get('values') or {})
    except (Invalid, ValueError) as err:
        return Response({'detail': str(err)}, status=status.HTTP_400_BAD_REQUEST)
    version = GymEconomyVersion.objects.create(gym_id=gym_id, name=name, values=values)
    return Response(_serialize(version, live), status=status.HTTP_201_CREATED)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def economy_version_detail(request, version_id):
    gym_id = _gym_id(request)
    if not gym_id or not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    version = _version_or_none(gym_id, version_id)
    if version is None:
        return Response(status=status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        version.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    try:
        if 'name' in request.data:
            version.name = _clean_name(request.data['name'])
        values = dict(version.values)
        values.update(_clean_values(request.data.get('set') or {}))
        for dotted in request.data.get('reset') or []:
            values.pop(str(dotted), None)
        version.values = values
    except (Invalid, ValueError) as err:
        return Response({'detail': str(err)}, status=status.HTTP_400_BAD_REQUEST)
    version.save()
    return Response(_serialize(version, _live_values(gym_id)))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def economy_version_publish(request, version_id):
    """Makes the version the gym's live economy. What was live is saved as its own version first (unless a version
    already holds exactly those settings), so a publish can always be taken back by publishing that one."""
    gym_id = _gym_id(request)
    if not gym_id or not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    version = _version_or_none(gym_id, version_id)
    if version is None:
        return Response(status=status.HTTP_404_NOT_FOUND)

    with transaction.atomic():
        live = _live_values(gym_id)
        snapshot = None
        if live != version.values and not GymEconomyVersion.objects.filter(gym_id=gym_id, values=live).exists():
            stamp = timezone.now().strftime('%Y-%m-%d %H:%M')
            snapshot = GymEconomyVersion.objects.create(
                gym_id=gym_id, name=f'Live before publishing {version.name} ({stamp})'[:MAX_NAME_LENGTH], values=live
            )
        GymEconomyOverride.objects.filter(gym_id=gym_id).delete()
        for dotted, value in version.values.items():
            section, _, key = dotted.partition('.')
            GymEconomyOverride.objects.create(gym_id=gym_id, section=section, key=key, value=value)
        version.published_at = timezone.now()
        version.save()
    now_live = _live_values(gym_id)
    return Response(
        {
            'published': _serialize(version, now_live),
            'snapshot': _serialize(snapshot, now_live) if snapshot else None,
        }
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def economy_recompute(request):
    """Re-prices every ended session of every member of this gym from the live economy, oldest first."""
    from wger.companion_ledger.accrual import rebuild_user

    gym_id = _gym_id(request)
    if not gym_id or not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    members = [
        profile.user
        for profile in UserProfile.objects.filter(gym_id=gym_id, user__workoutsession__isnull=False)
        .select_related('user')
        .distinct()
    ]
    results = [{'username': user.username, 'copper': rebuild_user(user)} for user in members]
    return Response({'users': len(results), 'results': results})
