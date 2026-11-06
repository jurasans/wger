# -*- coding: utf-8 -*-

# S-170 - trainers comment on a member's workout session; the member reads the thread under the session and in the
# Actions screen, and is pushed when a comment arrives.
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.companion_push import service as push_service
from wger.manager.models import WorkoutSession

from .member_admin_views import _manageable
from .models import SessionComment

MAX_LENGTH = 1000
RECENT = 200
PUSH_PREVIEW = 120


def _json(comment: SessionComment) -> dict:
    return {
        'id': comment.id,
        'session': str(comment.session_id),
        'session_date': comment.session.datetime_start.isoformat() if comment.session.datetime_start else None,
        'author': comment.author_name,
        'text': comment.text,
        'created_at': comment.created_at.isoformat(),
        'read': comment.read_at is not None,
    }


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def member_session_comments(request, user_id, session_id):
    """A trainer reads or adds to the thread under one of a member's sessions."""
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    session = get_object_or_404(WorkoutSession, pk=session_id, user=member)

    if request.method == 'GET':
        comments = SessionComment.objects.filter(session=session).select_related('session')
        return Response([_json(c) for c in comments])

    text = request.data.get('text')
    text = text.strip() if isinstance(text, str) else ''
    if not text or len(text) > MAX_LENGTH:
        return Response({'detail': 'bad_text'}, status=status.HTTP_400_BAD_REQUEST)
    author = request.user.get_full_name() or request.user.username
    comment = SessionComment.objects.create(session=session, author=request.user, author_name=author, text=text)

    when = session.datetime_start.strftime('%Y-%m-%d') if session.datetime_start else ''
    preview = text if len(text) <= PUSH_PREVIEW else text[: PUSH_PREVIEW - 1] + '…'
    title, body = push_service.message_for(member, 'session_comment', author=author, date=when, text=preview)
    push_service.notify_later(member, 'session_comment', title, body, url='/actions', tag=f'session-comment-{session.pk}')
    return Response(_json(comment), status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def my_session_comments(request):
    """The newest comments on the caller's own sessions."""
    comments = (
        SessionComment.objects.filter(session__user=request.user).select_related('session').order_by('-created_at')[:RECENT]
    )
    return Response([_json(c) for c in comments])


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def mark_my_session_comments_read(request):
    """Marks the given comment ids (all of the caller's unread ones when omitted) as read."""
    ids = request.data.get('ids')
    unread = SessionComment.objects.filter(session__user=request.user, read_at__isnull=True)
    if ids is not None:
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            return Response({'detail': 'bad_ids'}, status=status.HTTP_400_BAD_REQUEST)
        unread = unread.filter(id__in=ids)
    count = unread.update(read_at=timezone.now())
    return Response({'marked': count})
