# -*- coding: utf-8 -*-

# wger-companion S-136. The report endpoint is open to anonymous callers (a crash can happen before login), so it is
# throttled, size-limited and sanitised; reading the stored reports is instance-admin only.
import json
from datetime import timedelta

from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from . import events, reports
from .models import ClientErrorGroup, ClientErrorOccurrence, ClientErrorVisit

USER_REPORTS_PER_MINUTE = 60
ANONYMOUS_REPORTS_PER_MINUTE = 120
LIST_LIMIT = 500
USERS_PER_GROUP = 5


def _throttled(user, now) -> bool:
    """Counted from stored occurrences rather than DRF's cache throttle: this deployment's cache is a dummy backend,
    which would silently never throttle. Anonymous callers share one bucket since the client address behind the proxy
    is not trustworthy."""
    recent = ClientErrorOccurrence.objects.filter(created__gte=now - timedelta(minutes=1))
    if user.is_authenticated:
        return recent.filter(user=user).count() >= USER_REPORTS_PER_MINUTE
    return recent.filter(user__isnull=True).count() >= ANONYMOUS_REPORTS_PER_MINUTE


def _is_admin(user) -> bool:
    return bool(user.is_superuser or user.is_staff)


@api_view(['POST'])
@permission_classes([AllowAny])
def submit(request):
    if _throttled(request.user, timezone.now()):
        return Response({'detail': 'throttled'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    length = request.META.get('CONTENT_LENGTH')
    if length and length.isdigit() and int(length) > reports.MAX_BODY_BYTES:
        return Response({'detail': 'too_large'}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
    raw = request.body
    if len(raw) > reports.MAX_BODY_BYTES:
        return Response({'detail': 'too_large'}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return Response({'detail': 'invalid_json'}, status=status.HTTP_400_BAD_REQUEST)
    report = reports.sanitise(data)
    if report is None:
        return Response({'detail': 'invalid_report'}, status=status.HTTP_400_BAD_REQUEST)
    reports.record(report, request.user, request.META.get('HTTP_USER_AGENT', ''))
    return Response(status=status.HTTP_204_NO_CONTENT)


def _group_row(group, users, last_visited):
    return {
        'id': group.id,
        'fingerprint': group.fingerprint,
        'level': group.level,
        'message': group.message,
        'stack': group.stack,
        'path': group.path,
        'user_agent': group.user_agent,
        'bundle_hash': group.bundle_hash,
        'count': group.count,
        'first_seen': group.first_seen.isoformat(),
        'last_seen': group.last_seen.isoformat(),
        'resolved': group.resolved,
        'resolved_at': group.resolved_at.isoformat() if group.resolved_at else None,
        'reopened_at': group.reopened_at.isoformat() if group.reopened_at else None,
        'users': users,
        'is_new': last_visited is None or group.first_seen > last_visited,
        'reappeared': bool(group.reopened_at and (last_visited is None or group.reopened_at > last_visited)),
    }


def _users_by_group(group_ids):
    out = {gid: [] for gid in group_ids}
    rows = (
        ClientErrorOccurrence.objects.filter(group_id__in=group_ids)
        .values('group_id', 'username', 'trainer_username')
        .annotate(n=Count('id'))
        .order_by('-n')
    )
    for row in rows:
        label = row['username'] or 'anonymous'
        users = out[row['group_id']]
        if len(users) >= USERS_PER_GROUP or any(u['username'] == label for u in users):
            continue
        users.append({'username': label, 'count': row['n'], 'viewed_by_trainer': row['trainer_username'] or None})
    return out


def build_list(user, resolved=None, mark_visited=False):
    """Fingerprints by count. `new_since_last_visit` counts unresolved groups first seen, or reopened, since this
    admin last marked the list visited (the tab opening); the banner polls without marking so polling never clears the alert."""
    visit = ClientErrorVisit.objects.filter(user=user).first()
    last_visited = visit.last_visited if visit else None
    queryset = ClientErrorGroup.objects.all()
    if resolved in ('0', '1'):
        queryset = queryset.filter(resolved=resolved == '1')
    groups = list(queryset.order_by('-count', '-last_seen')[:LIST_LIMIT])
    users = _users_by_group([g.id for g in groups])

    unresolved = ClientErrorGroup.objects.filter(resolved=False)
    new_count = unresolved.filter(first_seen__gt=last_visited).count() if last_visited else unresolved.count()
    reappeared_count = (
        unresolved.filter(reopened_at__gt=last_visited).count() if last_visited else unresolved.filter(reopened_at__isnull=False).count()
    )

    now = timezone.now()
    if mark_visited:
        ClientErrorVisit.objects.update_or_create(user=user, defaults={'last_visited': now})

    return {
        'groups': [_group_row(g, users[g.id], last_visited) for g in groups],
        'new_since_last_visit': new_count,
        'reappeared_since_last_visit': reappeared_count,
        'last_visited': last_visited.isoformat() if last_visited else None,
        'bundle_alert': reports.bundle_alert(now),
    }


def set_resolved(group, want_resolved):
    group.resolved = want_resolved
    group.resolved_at = timezone.now() if want_resolved else None
    group.save(update_fields=['resolved', 'resolved_at'])


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def group_list(request):
    if not _is_admin(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    return Response(
        build_list(request.user, request.query_params.get('resolved'), request.query_params.get('mark_visited') == '1')
    )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def resolve(request, group_id):
    """Marks the group resolved (or, with `{"resolved": false}`, open again). A later occurrence re-opens it."""
    if not _is_admin(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    group = get_object_or_404(ClientErrorGroup, pk=group_id)
    want_resolved = request.data.get('resolved', True) if isinstance(request.data, dict) else True
    if not isinstance(want_resolved, bool):
        return Response({'detail': 'resolved must be a boolean'}, status=status.HTTP_400_BAD_REQUEST)
    set_resolved(group, want_resolved)
    return Response({'id': group.id, 'resolved': group.resolved})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def submit_events(request):
    """Batched product-analytics events. Signed-in callers only: an event with no account says nothing about usage."""
    if events.throttled(request.user, timezone.now()):
        return Response({'detail': 'throttled'}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    raw = request.body
    if len(raw) > events.MAX_BODY_BYTES:
        return Response({'detail': 'too_large'}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
    try:
        batch = events.sanitise_batch(json.loads(raw))
    except (ValueError, UnicodeDecodeError):
        return Response({'detail': 'invalid_json'}, status=status.HTTP_400_BAD_REQUEST)
    if batch is None:
        return Response({'detail': 'invalid_batch'}, status=status.HTTP_400_BAD_REQUEST)
    events.record_batch(batch, request.user)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def event_feed(request):
    if not _is_admin(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    params = request.query_params
    return Response(events.build_feed(exclude_users=params.getlist('exclude_user'), only_users=params.getlist('user'), name=params.get('name')))
