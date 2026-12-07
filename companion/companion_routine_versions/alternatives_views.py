# -*- coding: utf-8 -*-

# S-207 - the trainer's alternative exercises per routine exercise (slot entry), shown as a picture grid when a member
# swaps an exercise mid-session. Only the routine's owner reads or writes them; a coach edits through the member's
# login-as token like every other routine write.
from django.db import transaction
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.exercises.models import Exercise
from wger.manager.models import SlotEntry

from .models import SlotEntryAlternative

MAX_ALTERNATIVES = 4


class InvalidAlternatives(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def replace_alternatives(entry, exercise_ids):
    """Stores `exercise_ids` as the ordered picks of `entry`, replacing what was there. Raises InvalidAlternatives."""
    if not isinstance(exercise_ids, list) or not all(isinstance(i, int) and not isinstance(i, bool) for i in exercise_ids):
        raise InvalidAlternatives('invalid')
    ids = list(dict.fromkeys(exercise_ids))
    if len(ids) > MAX_ALTERNATIVES:
        raise InvalidAlternatives('too_many')
    if entry.exercise_id in ids:
        raise InvalidAlternatives('same_exercise')
    if Exercise.objects.filter(pk__in=ids).count() != len(ids):
        raise InvalidAlternatives('unknown_exercise')
    with transaction.atomic():
        entry.companion_alternatives.all().delete()
        SlotEntryAlternative.objects.bulk_create(
            [SlotEntryAlternative(slot_entry=entry, exercise_id=pk, order=position) for position, pk in enumerate(ids, start=1)]
        )
    return ids


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def routine_alternatives(request):
    try:
        routine_id = int(request.query_params.get('routine', ''))
    except ValueError:
        return Response({'detail': 'routine is required'}, status=status.HTTP_400_BAD_REQUEST)
    rows = SlotEntryAlternative.objects.filter(
        slot_entry__slot__day__routine_id=routine_id, slot_entry__slot__day__routine__user=request.user
    )
    picks = {}
    for row in rows:
        picks.setdefault(str(row.slot_entry_id), []).append(row.exercise_id)
    return Response(picks)


@api_view(['PUT'])
@permission_classes([IsAuthenticated])
def entry_alternatives(request, entry_id):
    entry = SlotEntry.objects.filter(pk=entry_id, slot__day__routine__user=request.user).first()
    if entry is None:
        return Response({'detail': 'entry_not_found'}, status=status.HTTP_404_NOT_FOUND)
    try:
        stored = replace_alternatives(entry, request.data.get('exercises'))
    except InvalidAlternatives as failure:
        return Response({'detail': failure.code}, status=status.HTTP_400_BAD_REQUEST)
    return Response({'exercises': stored})
