# -*- coding: utf-8 -*-

# S-125/S-92 - read-only aggregates the SPA's screens used to assemble from many requests. The Recovery tab needs, for every
# set in its lookback window, the exercise's primary/secondary muscles and the slot entry's type; building that from the
# logs meant one request per distinct exercise and one per routine. Here it is one query. The numbers that turn these
# rows into fatigue (decay, load weights, colours) stay on the client, unchanged.
import uuid

from django.db.models import Case, Count, DecimalField, F, Sum, When
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.manager.models import SlotEntry, WorkoutLog

from .earn import ASSISTANCE_WEIGHT_UNIT, latest_pr

MAX_ROWS = 5000
MAX_IDS = 200


def _int_list(raw):
    """Comma-separated ints from a query param: [] when absent, None when malformed or longer than MAX_IDS."""
    if not raw:
        return []
    try:
        ids = [int(part) for part in raw.split(',') if part]
    except ValueError:
        return None
    return ids if len(ids) <= MAX_IDS else None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def recovery_inputs(request):
    """The caller's own sets since `since` (ISO datetime), oldest first, each with what the recovery model needs: its
    session, reps, weight and unit (for relative volume, S-92), RIR, slot entry type and the exercise's muscles."""
    since = parse_datetime(request.query_params.get('since', ''))
    if since is None:
        return Response({'detail': 'since_required'}, status=status.HTTP_400_BAD_REQUEST)
    logs = (
        WorkoutLog.objects.filter(user=request.user, date__gte=since)
        .select_related('slot_entry', 'exercise')
        .prefetch_related('exercise__muscles', 'exercise__muscles_secondary')
        .order_by('date', 'id')[:MAX_ROWS]
    )
    rows = [
        {
            'date': log.date.isoformat(),
            'exercise': log.exercise_id,
            'session': None if log.session_id is None else str(log.session_id),
            'repetitions': None if log.repetitions is None else str(log.repetitions),
            'weight': None if log.weight is None else str(log.weight),
            'weight_unit': log.weight_unit_id,
            'rir': None if log.rir is None else str(log.rir),
            'slot_entry_type': log.slot_entry.type if log.slot_entry_id else None,
            'muscles': [m.id for m in log.exercise.muscles.all()],
            'muscles_secondary': [m.id for m in log.exercise.muscles_secondary.all()],
        }
        for log in logs
    ]
    return Response(rows)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def log_rows(request):
    """The caller's own sets in the shape of a workout log plus the exercise's category name, for the chart screens that
    used to fetch logs per exercise and then each exercise's info just to learn its category (S-125). `category` limits
    to one category, `exercise` (comma-separated ids) to those exercises, `since` (ISO datetime) to a window; with `latest=N` the newest N come back, otherwise everything in
    range up to MAX_ROWS. Always oldest first."""
    logs = WorkoutLog.objects.filter(user=request.user).select_related('exercise__category')
    since = request.query_params.get('since')
    if since:
        parsed = parse_datetime(since)
        if parsed is None:
            return Response({'detail': 'bad_since'}, status=status.HTTP_400_BAD_REQUEST)
        logs = logs.filter(date__gte=parsed)
    category = request.query_params.get('category')
    if category:
        logs = logs.filter(exercise__category__name=category)

    exercise_ids = _int_list(request.query_params.get('exercise'))
    if exercise_ids is None:
        return Response({'detail': 'bad_exercise'}, status=status.HTTP_400_BAD_REQUEST)
    if exercise_ids:
        logs = logs.filter(exercise_id__in=exercise_ids)

    latest = request.query_params.get('latest')
    if latest:
        try:
            count = min(max(int(latest), 1), MAX_ROWS)
        except ValueError:
            return Response({'detail': 'bad_latest'}, status=status.HTTP_400_BAD_REQUEST)
        chosen = list(logs.order_by('-date', '-id')[:count])[::-1]
    else:
        chosen = list(logs.order_by('date', 'id')[:MAX_ROWS])

    return Response(
        [
            {
                'id': str(log.id),
                'date': log.date.isoformat(),
                'session': None if log.session_id is None else str(log.session_id),
                'exercise': log.exercise_id,
                'routine': log.routine_id,
                'slot_entry': log.slot_entry_id,
                'repetitions_unit': log.repetitions_unit_id,
                'repetitions': None if log.repetitions is None else str(log.repetitions),
                'weight_unit': log.weight_unit_id,
                'weight': None if log.weight is None else str(log.weight),
                'rir': None if log.rir is None else str(log.rir),
                'category': log.exercise.category.name,
            }
            for log in chosen
        ]
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def latest_prs(request):
    """For each of the caller's `exercise` ids (comma-separated) that has ever set a PR, the latest one: the newest day
    whose best set beat all earlier days (the same rule as the earn engine, earn.latest_pr). Exercises without a PR are
    left out."""
    exercise_ids = _int_list(request.query_params.get('exercise'))
    if not exercise_ids:
        return Response({'detail': 'exercise_required'}, status=status.HTTP_400_BAD_REQUEST)
    logs = (
        WorkoutLog.objects.filter(user=request.user, exercise_id__in=exercise_ids)
        .order_by('date', 'id')
        .values_list('exercise_id', 'date', 'repetitions', 'weight', 'weight_unit_id')
    )
    by_exercise: dict[int, list] = {}
    for exercise_id, date, reps, weight, unit in logs:
        by_exercise.setdefault(exercise_id, []).append((date.isoformat(), reps, weight, unit))
    rows = []
    for exercise_id, entries in by_exercise.items():
        assistance = next((e[3] for e in entries if e[3] is not None), None) == ASSISTANCE_WEIGHT_UNIT
        pr = latest_pr(entries, assistance)
        if pr:
            rows.append({'exercise': exercise_id, **pr})
    return Response(rows)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def session_summaries(request):
    """Per requested session (`session`, comma-separated ids) of the caller's: the set count, total volume (earn.set_volume,
    summed in SQL) and the categories of the exercises trained, which is everything a collapsed history card shows.
    Sessions without sets come back with zeros."""
    raw = request.query_params.get('session', '')
    ids = [part for part in raw.split(',') if part]
    if not ids or len(ids) > MAX_IDS:
        return Response({'detail': 'session_required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        ids = [str(uuid.UUID(part)) for part in ids]
    except ValueError:
        return Response({'detail': 'bad_session'}, status=status.HTTP_400_BAD_REQUEST)
    logs = WorkoutLog.objects.filter(user=request.user, session_id__in=ids)
    totals = {
        str(row['session_id']): row
        for row in logs.order_by().values('session_id').annotate(
            sets=Count('id'),
            volume=Sum(
                Case(
                    When(weight__gt=0, then=F('repetitions') * F('weight')),
                    default=0,
                    output_field=DecimalField(max_digits=20, decimal_places=4),
                )
            ),
        )
    }
    categories: dict[str, list[str]] = {}
    for session_id, name in logs.values_list('session_id', 'exercise__category__name').distinct().order_by('exercise__category__name'):
        categories.setdefault(str(session_id), []).append(name)
    return Response(
        [
            {
                'session': session_id,
                'sets': totals.get(session_id, {}).get('sets', 0),
                'volume': float(totals.get(session_id, {}).get('volume') or 0),
                'categories': categories.get(session_id, []),
            }
            for session_id in ids
        ]
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def routine_exercises(request):
    """Ids of every exercise in the caller's own non-template routines, which is all the Stats exercise picker needs;
    reading it off each routine's structure cost one request per routine."""
    ids = (
        SlotEntry.objects.filter(slot__day__routine__user=request.user, slot__day__routine__is_template=False)
        .order_by('exercise_id')
        .values_list('exercise_id', flat=True)
        .distinct()
    )
    return Response(list(ids))
