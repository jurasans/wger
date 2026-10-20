# -*- coding: utf-8 -*-

# wger-companion S-63. History belongs to a user (`user` on every row); the caller is that user, or a gym trainer/manager
# naming a member with `user` - the same gating as trainer/login-as. The SPA normally reaches a member's history through
# the member's own login-as token and says who the real author is with `author_username`.
import re
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.gym.helpers import is_same_gym
from wger.manager.models import Routine

from .models import RoutineVersion

MAX_YAML_BYTES = 256 * 1024
LIST_LIMIT = 200
# A rapid run of editor edits is one version: an `edit` by the same author, untouched for less than this, is amended in
# place instead of stacking another row. Any message/tag, and every non-`edit` kind, ends the run.
COALESCE_WINDOW = timedelta(hours=2)
GYM_PERMS = ('gym.gym_trainer', 'gym.manage_gym', 'gym.manage_gyms')


def _is_staff_role(user):
    return any(user.has_perm(p) for p in GYM_PERMS)


def _may_coach(trainer, member):
    if trainer.id == member.id or not _is_staff_role(trainer) or _is_staff_role(member):
        return False
    return trainer.has_perm('gym.manage_gyms') or is_same_gym(trainer, member)


def _target(request, raw):
    """The user whose history this is: the caller, or a member the caller coaches. None = not allowed (404, so a user id
    outside the caller's gym is indistinguishable from a missing one)."""
    if raw in (None, '', request.user.id, str(request.user.id)):
        return request.user
    try:
        member = User.objects.filter(pk=int(raw)).first()
    except (TypeError, ValueError):
        return None
    return member if member and _may_coach(request.user, member) else None


def _author(request, target, username):
    if not username or username == request.user.username:
        return request.user
    author = User.objects.filter(username=username).first()
    return author if author and (author.id == target.id or _may_coach(author, target)) else None


def _row(v, with_yaml=False):
    out = {
        'id': v.id,
        'routine': v.routine_id,
        'number': v.number,
        'parent': v.parent_id,
        'restored_from': v.restored_from_id,
        'checksum': v.checksum,
        'kind': v.kind,
        'author_id': v.author_id,
        'author_name': v.author_name,
        'message': v.message,
        'tag': v.tag,
        'created_at': v.created_at.isoformat(),
        'updated_at': v.updated_at.isoformat(),
    }
    if with_yaml:
        out['yaml'] = v.yaml
    return out


def _bad(detail):
    return Response({'detail': detail}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def versions(request):
    raw_user = request.query_params.get('user') if request.method == 'GET' else (request.data or {}).get('user')
    target = _target(request, raw_user)
    if target is None:
        return Response(status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        try:
            routine = int(request.query_params.get('routine', ''))
        except ValueError:
            return _bad('routine is required')
        rows = RoutineVersion.objects.filter(user=target, routine_id=routine)[:LIST_LIMIT]
        return Response({'results': [_row(v) for v in rows]})

    return _create(request, target)


def _create(request, target):
    data = request.data if isinstance(request.data, dict) else {}
    kind = data.get('kind')
    text = data.get('yaml')
    checksum = data.get('checksum')
    message = str(data.get('message') or '').strip()
    tag = str(data.get('tag') or '').strip()
    if kind not in dict(RoutineVersion.KINDS):
        return _bad('kind')
    if not isinstance(text, str) or not text.strip() or len(text.encode()) > MAX_YAML_BYTES:
        return _bad('yaml')
    if not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-f]{16}', checksum):
        return _bad('checksum')
    if len(message) > 200 or len(tag) > 40:
        return _bad('message_or_tag_too_long')
    try:
        routine_id = int(data.get('routine'))
    except (TypeError, ValueError):
        return _bad('routine')
    if not Routine.objects.filter(pk=routine_id, user=target).exists():
        return Response(status=status.HTTP_404_NOT_FOUND)
    author = _author(request, target, data.get('author_username'))
    if author is None:
        return Response(status=status.HTTP_403_FORBIDDEN)

    restored_from = None
    if data.get('restored_from') is not None:
        restored_from = RoutineVersion.objects.filter(pk=data['restored_from'], user=target, routine_id=routine_id).first()
        if restored_from is None:
            return _bad('restored_from')

    for _ in range(3):
        try:
            with transaction.atomic():
                return _write(target, routine_id, author, kind, text, checksum, message, tag, restored_from, bool(data.get('coalesce')))
        except IntegrityError:
            continue
    return Response({'detail': 'conflict'}, status=status.HTTP_409_CONFLICT)


def _tell_owner(target, author, routine_id):
    """A coach changed the member's routine: one push per routine per ten minutes, however many edits that took."""
    from wger.companion_push import service

    bucket = int(timezone.now().timestamp() // 600)
    if not service.claim(target, 'routine_changed', f'{routine_id}:{bucket}'):
        return
    routine = Routine.objects.filter(pk=routine_id).first()
    title, body = service.message_for(target, 'routine_changed', author=author.get_full_name() or author.username, routine=routine.name if routine else '')
    service.notify_later(target, 'routine_changed', title, body, f'/go/edit_routine?id={routine_id}', f'routine_changed:{routine_id}')


def _write(target, routine_id, author, kind, text, checksum, message, tag, restored_from, coalesce):
    latest = RoutineVersion.objects.select_for_update().filter(user=target, routine_id=routine_id).first()

    def answer(version, created=False, amended=False):
        return Response(
            {'version': _row(version), 'created': created, 'amended': amended},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    if latest and (kind == 'baseline' or latest.checksum == checksum):
        return answer(latest)

    if (
        latest
        and coalesce
        and kind == 'edit'
        and latest.kind == 'edit'
        and not latest.message
        and not latest.tag
        and latest.author_id == author.id
        and timezone.now() - latest.updated_at < COALESCE_WINDOW
    ):
        parent = latest.parent
        if parent and parent.checksum == checksum:
            latest.delete()
            return answer(parent, amended=True)
        latest.yaml, latest.checksum = text, checksum
        latest.save(update_fields=['yaml', 'checksum', 'updated_at'])
        return answer(latest, amended=True)

    version = RoutineVersion.objects.create(
        user=target,
        routine_id=routine_id,
        number=(latest.number if latest else 0) + 1,
        parent=latest,
        restored_from=restored_from,
        yaml=text,
        checksum=checksum,
        kind=kind,
        author=author,
        author_name=author.get_full_name() or author.username,
        message=message,
        tag=tag,
    )
    if kind != 'baseline' and author.id != target.id:
        _tell_owner(target, author, routine_id)
    return answer(version, created=True)


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
def version_detail(request, version_id):
    version = get_object_or_404(RoutineVersion, pk=version_id)
    if _target(request, version.user_id) is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    if request.method == 'GET':
        return Response(_row(version, with_yaml=True))

    data = request.data if isinstance(request.data, dict) else {}
    for field, limit in (('message', 200), ('tag', 40)):
        if field in data:
            value = str(data[field] or '').strip()
            if len(value) > limit:
                return _bad(field)
            setattr(version, field, value)
    version.save(update_fields=['message', 'tag', 'updated_at'])
    return Response(_row(version))
