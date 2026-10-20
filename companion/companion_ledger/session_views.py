# -*- coding: utf-8 -*-

# S-124 - finishing a session as ONE atomic, idempotent request. The SPA used to POST every set, then PATCH the notes,
# then PATCH the session end, each its own call, so a dropped connection or a double tap left a half-synced session
# and a retry had to guess what had already landed. Here the whole batch is written in one transaction (all of it or
# none of it), and every set carries the client's own row key, remembered in FinishedRow, so replaying the same
# request - a retry, a second device, a double tap - returns the same logs instead of writing them again. Sets go
# through wger's own serializers, so validation and limits are exactly the normal API's. The earn accrual (S-100)
# already listens to these saves and runs once the transaction commits.
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Max, Min
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.manager.api.serializers import WorkoutLogSerializer, WorkoutSessionSerializer
from wger.manager.models import Routine, SlotEntry, WorkoutLog, WorkoutSession

from .models import FinishedRow

MAX_SETS = 500
LOG_FIELDS = (
    'date',
    'exercise',
    'routine',
    'slot_entry',
    'repetitions_unit',
    'repetitions',
    'weight_unit',
    'weight',
    'rir',
)
# What a member can change about a set after it was first written; the rest (exercise, slot) is fixed by its row key.
VALUE_FIELDS = ('date', 'repetitions_unit', 'repetitions', 'weight_unit', 'weight', 'rir')
CLEARABLE_FIELDS = ('weight_unit', 'weight', 'rir')


def _changed_values(log, row) -> dict:
    """The value fields of a replayed row that differ from the log already written for its key. A field the row leaves
    out (a weight the member cleared) counts as cleared."""
    changes = {}
    for field in VALUE_FIELDS:
        new = row.get(field)
        if new is None and field not in CLEARABLE_FIELDS:
            continue
        old = getattr(log, f'{field}_id' if field.endswith('_unit') else field)
        if field == 'date':
            same = parse_datetime(new) == old if isinstance(new, str) else False
        elif new is None or old is None:
            same = new is None and old is None
        elif field.endswith('_unit'):
            same = int(new) == old
        else:
            try:
                same = Decimal(str(new)) == Decimal(str(old))
            except InvalidOperation:
                same = False
        if not same:
            changes[field] = new
    return changes


def _bad(detail, code=status.HTTP_400_BAD_REQUEST):
    return Response({'detail': detail}, status=code)


IDLE_BEFORE_FIRST_SET = timedelta(hours=3)


def _rebased_start(session):
    """A session opened and then left idle (started yesterday, trained today) would end up dated to the day it was
    opened, with sets after its own end. When the first set landed more than IDLE_BEFORE_FIRST_SET after the start,
    the workout really began at that set. Elapsed time, not the calendar day, so 11pm to 1am is never touched.
    Returns None when the start stands."""
    first_set = WorkoutLog.objects.filter(session=session).aggregate(first=Min('date'))['first']
    if session.datetime_start and first_set and first_set - session.datetime_start > IDLE_BEFORE_FIRST_SET:
        return first_set
    return None


def _fitted_end(session, requested, start=None):
    """A session left open past wger's maximum length (a forgotten workout finished hours later) can never be closed at
    'now'. The end is moved back to the last set logged, never past the maximum, so the member's sets are kept and the
    session closes instead of being refused on every retry. Returns None when the requested end already fits."""
    start = start or session.datetime_start
    end = parse_datetime(requested) if isinstance(requested, str) else None
    if start is None or end is None or end - start <= session.max_duration():
        return None
    last_set = WorkoutLog.objects.filter(session=session).aggregate(last=Max('date'))['last']
    return min(end, max(last_set or start, start), start + session.max_duration())


class Refusal(Exception):
    """Raised inside the transaction so everything already written for this request is rolled back."""

    def __init__(self, detail, code=status.HTTP_400_BAD_REQUEST):
        super().__init__(detail)
        self.detail = detail
        self.code = code


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def session_finish(request):
    """Writes the given sets (each `{key, ...log fields}`), then the session's end, notes and optional start backfill,
    in one transaction. `end` false leaves the session open (only the sets and notes are written)."""
    data = request.data
    rows = data.get('logs', [])
    if not isinstance(rows, list) or len(rows) > MAX_SETS:
        return _bad('logs_invalid')
    keys = []
    for row in rows:
        key = row.get('key') if isinstance(row, dict) else None
        if not isinstance(key, str) or not 0 < len(key) <= 100:
            return _bad('log_key_required')
        keys.append(key)
    if len(set(keys)) != len(keys):
        return _bad('log_keys_must_be_unique')
    remove_keys = data.get('remove_keys', [])
    if not isinstance(remove_keys, list) or len(remove_keys) > MAX_SETS or not all(isinstance(k, str) for k in remove_keys):
        return _bad('remove_keys_invalid')

    try:
        session_id = str(data.get('session'))
        session = WorkoutSession.objects.filter(pk=session_id, user=request.user).first()
    except (ValueError, TypeError):
        session = None
    if session is None:
        return _bad('session_not_found', status.HTTP_404_NOT_FOUND)

    end_adjusted = False
    try:
        with transaction.atomic():
            # One finish at a time per user, so two devices replaying the same batch cannot both see "not written yet".
            User.objects.select_for_update().get(pk=request.user.pk)
            written = {r.row_key: r.log_id for r in FinishedRow.objects.filter(session=session)}
            results = []
            for row in rows:
                key = row['key']
                if key in written:
                    existing = WorkoutLog.objects.filter(pk=written[key], user=request.user).first()
                    changes = _changed_values(existing, row) if existing else {}
                    if changes:
                        serializer = WorkoutLogSerializer(existing, data=changes, partial=True, context={'request': request})
                        serializer.is_valid(raise_exception=True)
                        serializer.save()
                    results.append({'key': key, 'id': str(written[key]), 'replayed': True})
                    continue
                payload = {field: row[field] for field in LOG_FIELDS if row.get(field) is not None}
                payload['session'] = str(session.pk)
                routine_id = payload.get('routine')
                if routine_id is not None and not Routine.objects.filter(pk=routine_id, user=request.user).exists():
                    raise Refusal('routine_not_yours', status.HTTP_403_FORBIDDEN)
                slot_entry_id = payload.get('slot_entry')
                if slot_entry_id is not None and not SlotEntry.objects.filter(
                    pk=slot_entry_id, slot__day__routine__user=request.user
                ).exists():
                    raise Refusal('slot_entry_not_yours', status.HTTP_403_FORBIDDEN)
                serializer = WorkoutLogSerializer(data=payload, context={'request': request})
                serializer.is_valid(raise_exception=True)
                log = serializer.save(user=request.user)
                FinishedRow.objects.create(session=session, row_key=key, log=log)
                results.append({'key': key, 'id': str(log.pk), 'replayed': False})

            # Sets the member un-did or deleted after an earlier sync had already written them.
            gone = [k for k in remove_keys if k not in keys]
            if gone:
                WorkoutLog.objects.filter(pk__in=FinishedRow.objects.filter(session=session, row_key__in=gone).values('log_id'), user=request.user).delete()

            patch = {}
            rebased = _rebased_start(session)
            if rebased:
                patch['datetime_start'] = rebased.isoformat()
            if data.get('end'):
                end = data.get('datetime_end')
                if not end:
                    raise Refusal('datetime_end_required')
                fitted = _fitted_end(session, end, rebased)
                end_adjusted = fitted is not None
                patch['datetime_end'] = fitted.isoformat() if fitted else end
                if data.get('backfill_start') and not session.datetime_start:
                    patch['datetime_start'] = end
            if isinstance(data.get('notes'), str):
                patch['notes'] = data['notes']
            if patch:
                serializer = WorkoutSessionSerializer(session, data=patch, partial=True, context={'request': request})
                serializer.is_valid(raise_exception=True)
                session = serializer.save()

    except Refusal as refusal:
        return _bad(refusal.detail, refusal.code)

    return Response({'session': WorkoutSessionSerializer(session).data, 'logs': results, 'end_adjusted': end_adjusted})
