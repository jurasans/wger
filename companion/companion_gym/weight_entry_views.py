# -*- coding: utf-8 -*-

# S-204 - a trainer reads and writes a member's body weight. The member's own app may hide it (S-203), so this is the
# only way staff enter it for them. Writes go through wger's own weight serializer and body-weight category, exactly as
# the normal weight API does, in the member's own weight unit and calendar day.
import datetime
from types import SimpleNamespace

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.measurements.models import Category, Measurement
from wger.measurements.models.measurement import MeasurementSource
from wger.weight.api.serializers import WeightEntrySerializer

from .measurement_views import _user_zone
from .member_admin_views import _audit, _manageable

MAX_ROWS = 60


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def member_weight(request, user_id):
    """GET the member's latest weight entries (newest first); POST `{weight, date?}` sets that day's entry (the
    member's own calendar day, today when omitted): the existing user-entered entry is updated, otherwise one is created."""
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_403_FORBIDDEN)
    # The serializer reads the unit off `context['request'].user`; the unit that matters is the member's.
    context = {'request': SimpleNamespace(user=member)}

    if request.method == 'GET':
        rows = Measurement.body_weight_for(member).order_by('-date', '-id')[:MAX_ROWS]
        return Response(WeightEntrySerializer(rows, many=True, context=context).data)

    zone = _user_zone(member)
    raw_day = request.data.get('date')
    try:
        day = datetime.date.fromisoformat(str(raw_day)) if raw_day else timezone.now().astimezone(zone).date()
    except ValueError:
        return Response({'detail': 'invalid_date'}, status=status.HTTP_400_BAD_REQUEST)
    start = datetime.datetime.combine(day, datetime.time.min, tzinfo=zone)
    end = start + datetime.timedelta(days=1)
    noon = start + datetime.timedelta(hours=12)
    unit = member.userprofile.weight_unit
    provenance = {'unit': unit, 'entered_by': request.user.username}

    with transaction.atomic():
        category = Category.get_or_create_body_weight(member, unit=unit)
        Category.objects.select_for_update().get(pk=category.pk)
        same_day = (
            Measurement.body_weight_for(member)
            .filter(source=MeasurementSource.USER, external_id__isnull=True, date__gte=start, date__lt=end)
            .order_by('-id')
            .first()
        )
        if same_day:
            serializer = WeightEntrySerializer(same_day, data={'weight': request.data.get('weight')}, partial=True, context=context)
            serializer.is_valid(raise_exception=True)
            saved = serializer.save(extra_data={**(same_day.extra_data or {}), **provenance})
        else:
            serializer = WeightEntrySerializer(data={'weight': request.data.get('weight'), 'date': noon.isoformat()}, context=context)
            serializer.is_valid(raise_exception=True)
            saved = serializer.save(category=category, extra_data=provenance)
        _audit(request, member.username, 'weight_logged', day.isoformat())
    return Response(WeightEntrySerializer(saved, context=context).data, status=status.HTTP_200_OK if same_day else status.HTTP_201_CREATED)
