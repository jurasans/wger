# -*- coding: utf-8 -*-

# S-123 - idempotent measurement writes. wger gives categories no unique name and measurements no unique day, so the
# SPA used to create its default categories and upsert "today's value" itself, with read-then-write races that made
# duplicate categories and same-day rows. These two endpoints do the read-then-write on the server, serialized per
# user, and go through wger's own serializers so validation and limits are exactly the ones the normal API applies.
import datetime
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.measurements.api.serializers import CategorySerializer, MeasurementSerializer
from wger.measurements.models import Category, Measurement
from wger.measurements.models.measurement import MeasurementSource
from wger.weight.api.serializers import WeightEntrySerializer

MAX_ENSURED = 50
DEFAULT_PER_CATEGORY = 60
MAX_PER_CATEGORY = 200


def _lock_user(user):
    """Serializes this user's writes, so two devices (or two tabs) cannot both decide something is missing."""
    User.objects.select_for_update().get(pk=user.pk)


def _user_zone(user):
    name = getattr(getattr(user, 'userprofile', None), 'time_zone', '') or ''
    try:
        return ZoneInfo(name) if name else timezone.get_current_timezone()
    except Exception:
        return timezone.get_current_timezone()


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def ensure_categories(request):
    """Creates whichever of `categories` ([{name, unit}]) the user does not have yet, matched by exact name, and
    returns every category of the user. Idempotent and safe under concurrent calls."""
    wanted = request.data.get('categories')
    if not isinstance(wanted, list) or not 0 < len(wanted) <= MAX_ENSURED:
        return Response({'detail': 'categories_required'}, status=status.HTTP_400_BAD_REQUEST)
    cleaned = []
    for item in wanted:
        name, unit = (item or {}).get('name'), (item or {}).get('unit')
        if not isinstance(name, str) or not name.strip() or not isinstance(unit, str):
            return Response({'detail': 'invalid_category'}, status=status.HTTP_400_BAD_REQUEST)
        cleaned.append((name.strip(), unit.strip()))

    created = []
    with transaction.atomic():
        _lock_user(request.user)
        existing = {c.name for c in Category.objects.filter(user=request.user)}
        for name, unit in cleaned:
            if name in existing:
                continue
            serializer = CategorySerializer(data={'name': name, 'unit': unit}, context={'request': request})
            serializer.is_valid(raise_exception=True)
            serializer.save(user=request.user)
            existing.add(name)
            created.append(name)
    categories = Category.objects.filter(user=request.user)
    return Response({'created': created, 'categories': CategorySerializer(categories, many=True).data})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def upsert_measurement(request):
    """Sets the user's value for one category on one calendar day (`date`, YYYY-MM-DD, the user's own day): the
    existing user-entered row is updated in place, otherwise one is created. Extra same-day user rows left by the old
    client race are collapsed into the newest. Health-sync rows are never touched."""
    category = get_object_or_404(Category, pk=request.data.get('category'), user=request.user)
    try:
        day = datetime.date.fromisoformat(str(request.data.get('date')))
    except ValueError:
        return Response({'detail': 'invalid_date'}, status=status.HTTP_400_BAD_REQUEST)

    zone = _user_zone(request.user)
    start = datetime.datetime.combine(day, datetime.time.min, tzinfo=zone)
    end = start + datetime.timedelta(days=1)

    with transaction.atomic():
        Category.objects.select_for_update().get(pk=category.pk)
        same_day = list(
            Measurement.objects.filter(
                category=category, source=MeasurementSource.USER, external_id__isnull=True, date__gte=start, date__lt=end
            ).order_by('-id')
        )
        payload = {'category': str(category.pk), 'value': request.data.get('value'), 'date': day.isoformat(), 'notes': ''}
        if same_day:
            keep, extras = same_day[0], same_day[1:]
            serializer = MeasurementSerializer(keep, data={'value': payload['value']}, partial=True, context={'request': request})
        else:
            keep, extras = None, []
            serializer = MeasurementSerializer(data=payload, context={'request': request})
        serializer.is_valid(raise_exception=True)
        saved = serializer.save()
        for extra in extras:
            extra.delete()
    return Response(MeasurementSerializer(saved).data, status=status.HTTP_200_OK if keep else status.HTTP_201_CREATED)


def _bounded(raw, default, low, high):
    try:
        return max(low, min(high, int(raw)))
    except (TypeError, ValueError):
        return default


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def history(request):
    """The Metrics screen's whole read in one response: every category of the user (wger's own CategorySerializer shape)
    each carrying `measurements`, its latest `per_category` rows newest first (MeasurementSerializer shape; default 60,
    clamped 1..200). `weight=N` (1..200) adds `weight`, the latest N body-weight entries in WeightEntrySerializer shape
    and the user's weight unit, so a screen that charts weight needs no second request. Read-only, request.user's own
    data only. Two queries (categories, one windowed read of the measurements) instead of one per category."""
    per_category = _bounded(request.query_params.get('per_category'), DEFAULT_PER_CATEGORY, 1, MAX_PER_CATEGORY)
    categories = list(Category.objects.filter(user=request.user))

    by_category = {category.pk: [] for category in categories}
    newest_first = Measurement.objects.filter(category__user=request.user).annotate(
        rank=Window(RowNumber(), partition_by=F('category_id'), order_by=[F('date').desc(), F('id').desc()])
    )
    for row in Measurement.objects.filter(pk__in=newest_first.filter(rank__lte=per_category).values('pk')).order_by(
        '-date', '-id'
    ):
        by_category[row.category_id].append(row)

    payload = {'categories': []}
    for category in categories:
        data = CategorySerializer(category).data
        data['measurements'] = MeasurementSerializer(by_category[category.pk], many=True).data
        payload['categories'].append(data)

    if 'weight' in request.query_params:
        count = _bounded(request.query_params.get('weight'), DEFAULT_PER_CATEGORY, 1, MAX_PER_CATEGORY)
        rows = Measurement.body_weight_for(request.user).select_related('category').order_by('-date', '-id')[:count]
        payload['weight'] = WeightEntrySerializer(rows, many=True, context={'request': request}).data
    return Response(payload)
