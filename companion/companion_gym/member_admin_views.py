# -*- coding: utf-8 -*-

# wger-companion S-150 - a trainer's view of the gym roster as a member page: create, edit, deactivate and remove member
# accounts, one-time set-password links, a read-only overview and an audit log. Additive JSON endpoints; wger's own gym
# views are untouched. Gym is always the requester's own, a trainer touches plain members only, hard delete is for
# managers.
import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, F, Max, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from wger.gym.models import GymUserConfig
from wger.manager.models import WorkoutLog, WorkoutSession

from .models import MemberAuditEntry, MemberInvite
from .views import _gym_id, _is_manager, _is_trainer

INVITE_DAYS = 7
STAFF_PERMS = ('gym.gym_trainer', 'gym.manage_gym', 'gym.manage_gyms')
OVERVIEW_SESSIONS = 15


class InviteAcceptThrottle(AnonRateThrottle):
    rate = '20/hour'


def _is_staff_account(user) -> bool:
    return user.is_superuser or any(user.has_perm(p) for p in STAFF_PERMS)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _audit(request, target_username, action, detail=''):
    MemberAuditEntry.objects.create(
        gym_id=_gym_id(request),
        actor=request.user,
        actor_username=request.user.username,
        target_username=target_username,
        action=action,
        detail=detail[:300],
    )


def _new_invite(request, user) -> str:
    MemberInvite.objects.filter(user=user, used_at__isnull=True).delete()
    token = secrets.token_urlsafe(32)
    MemberInvite.objects.create(
        user=user,
        token_hash=_hash(token),
        created_by=request.user,
        expires_at=timezone.now() + timedelta(days=INVITE_DAYS),
    )
    return token


def _member_json(user) -> dict:
    return {
        'id': user.id,
        'username': user.username,
        'first_name': user.first_name,
        'last_name': user.last_name,
        'full_name': user.get_full_name(),
        'email': user.email,
        'is_active': user.is_active,
        'last_login': user.last_login,
        'date_joined': user.date_joined,
        'has_password': user.has_usable_password(),
    }


def _manageable(request, user_id):
    """The member this request may act on, else None. A trainer reaches plain members of their own gym only; managers
    also reach other staff of that gym, never superusers and never themselves."""
    gym_id = _gym_id(request)
    if not gym_id or not _is_trainer(request.user):
        return None
    user = get_object_or_404(User.objects.select_related('userprofile'), pk=user_id, userprofile__gym_id=gym_id)
    if user.is_superuser or user.id == request.user.id:
        return None
    if _is_staff_account(user) and not _is_manager(request.user):
        return None
    return user


def remove_member_files(member):
    # Imported lazily: member_records_views imports this module's helpers.
    from .member_records_views import remove_member_files as remove

    remove(member)


def _clean_fields(data, require_username):
    errors = {}
    fields = {}
    if require_username:
        username = str(data.get('username', '')).strip()
        if not username or len(username) > 150:
            errors['username'] = 'required'
        elif User.objects.filter(username__iexact=username).exists():
            errors['username'] = 'taken'
        fields['username'] = username
    for key in ('first_name', 'last_name'):
        if key in data:
            value = str(data.get(key) or '').strip()
            if len(value) > 150:
                errors[key] = 'too_long'
            fields[key] = value
    if 'email' in data:
        email = str(data.get('email') or '').strip()
        try:
            if email:
                validate_email(email)
        except ValidationError:
            errors['email'] = 'invalid'
        fields['email'] = email
    return fields, errors


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def member_create(request):
    gym_id = _gym_id(request)
    if not gym_id or not _is_trainer(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    fields, errors = _clean_fields(request.data, require_username=True)
    if errors:
        return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        user = User.objects.create_user(fields['username'], fields.get('email', ''))
        user.set_unusable_password()
        user.first_name = fields.get('first_name', '')
        user.last_name = fields.get('last_name', '')
        user.save()
        user.userprofile.gym_id = gym_id
        user.userprofile.save()
        group = Group.objects.filter(name='gym_member').first()
        if group:
            user.groups.add(group)
        GymUserConfig.objects.get_or_create(user=user, defaults={'gym_id': gym_id})
        token = _new_invite(request, user)
        _audit(request, user.username, 'create')
    return Response({'member': _member_json(user), 'invite_token': token, 'invite_days': INVITE_DAYS}, status=201)


@api_view(['GET', 'PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def member_detail(request, user_id):
    user = _manageable(request, user_id)
    if user is None:
        return Response(status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response(_member_json(user))

    if request.method == 'PATCH':
        fields, errors = _clean_fields(request.data, require_username=False)
        if errors:
            return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)
        changed = [k for k, v in fields.items() if getattr(user, k) != v]
        for key, value in fields.items():
            setattr(user, key, value)
        user.save()
        if changed:
            _audit(request, user.username, 'edit', ', '.join(changed))
        return Response(_member_json(user))

    if not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    if request.data.get('confirm_username') != user.username:
        return Response({'errors': {'confirm_username': 'mismatch'}}, status=status.HTTP_400_BAD_REQUEST)
    username = user.username
    with transaction.atomic():
        _audit(request, username, 'delete')
        remove_member_files(user)
        user.delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def member_set_active(request, user_id):
    user = _manageable(request, user_id)
    if user is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    active = bool(request.data.get('active'))
    if user.is_active != active:
        user.is_active = active
        user.save(update_fields=['is_active'])
        _audit(request, user.username, 'reactivate' if active else 'deactivate')
    return Response(_member_json(user))


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def member_reset_link(request, user_id):
    user = _manageable(request, user_id)
    if user is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    token = _new_invite(request, user)
    _audit(request, user.username, 'reset_link')
    return Response({'invite_token': token, 'invite_days': INVITE_DAYS})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def member_overview(request, user_id):
    user = _manageable(request, user_id)
    if user is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    sessions = WorkoutSession.objects.filter(user=user)
    recent = list(sessions.order_by('-datetime_start')[:OVERVIEW_SESSIONS])
    ids = [s.id for s in recent]
    per_session = {
        row['session']: row
        for row in WorkoutLog.objects.filter(session_id__in=ids)
        .values('session')
        .annotate(sets=Count('id'), volume=Sum(F('weight') * F('repetitions')))
    }
    since = timezone.now() - timedelta(days=30)
    return Response(
        {
            'member': _member_json(user),
            'totals': {
                'sessions': sessions.filter(datetime_end__isnull=False).count(),
                'last_30_days': sessions.filter(datetime_end__isnull=False, datetime_start__gte=since).count(),
                'last_trained': sessions.filter(datetime_end__isnull=False).aggregate(m=Max('datetime_start'))['m'],
            },
            'sessions': [
                {
                    'id': str(s.id),
                    'start': s.datetime_start,
                    'end': s.datetime_end,
                    'routine': s.routine_id,
                    'day': s.day_id,
                    'sets': per_session.get(s.id, {}).get('sets', 0),
                    'volume': float(per_session.get(s.id, {}).get('volume') or 0),
                }
                for s in recent
            ],
        }
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def member_audit(request):
    if not _is_manager(request.user) or not _gym_id(request):
        return Response(status=status.HTTP_403_FORBIDDEN)
    entries = MemberAuditEntry.objects.filter(gym_id=_gym_id(request))[:200]
    return Response(
        [
            {
                'actor': e.actor_username,
                'target': e.target_username,
                'action': e.action,
                'detail': e.detail,
                'at': e.created_at,
            }
            for e in entries
        ]
    )


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([InviteAcceptThrottle])
def invite_accept(request):
    """Public: trade a valid one-time token for a first password. A used, expired or unknown token all answer the same
    404 so the endpoint cannot be used to probe accounts."""
    token = str(request.data.get('token', ''))
    password = str(request.data.get('password', ''))
    invite = (
        MemberInvite.objects.select_related('user')
        .filter(token_hash=_hash(token), used_at__isnull=True, expires_at__gt=timezone.now())
        .first()
    )
    if invite is None or not invite.user.is_active:
        return Response(status=status.HTTP_404_NOT_FOUND)
    try:
        validate_password(password, invite.user)
    except ValidationError as e:
        return Response({'errors': {'password': list(e.messages)}}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        invite.user.set_password(password)
        invite.user.save(update_fields=['password'])
        invite.used_at = timezone.now()
        invite.save(update_fields=['used_at'])
    return Response({'username': invite.user.username})
