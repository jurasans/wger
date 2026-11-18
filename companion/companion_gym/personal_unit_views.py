# -*- coding: utf-8 -*-

# A member's own serving units for any food ("my mug = 350 g"). Each is a real IngredientWeightUnit so a diary entry can
# log in it, plus a PersonalUnit row that owns it (see privacy.py for who may see it). wger's diary FK to a unit
# cascades, so a delete only retires the unit and an edit retires the old one and makes a new one: past days never change.
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.nutrition.models import Ingredient, IngredientWeightUnit

from .models import PersonalUnit
from .privacy import CUSTOM_FOOD_SOURCE

MAX_UNITS = 300
MAX_NAME = 30
MAX_GRAMS = 99999


def _json(personal: PersonalUnit) -> dict:
    unit = personal.unit
    return {
        'id': unit.pk,
        'ingredient': unit.ingredient_id,
        'ingredient_name': unit.ingredient.name,
        'name': unit.name,
        'gram': unit.gram,
        'retired': personal.retired_at is not None,
    }


def _active(user):
    return PersonalUnit.objects.filter(user=user, retired_at__isnull=True).select_related('unit__ingredient')


def _all(user):
    return PersonalUnit.objects.filter(user=user).select_related('unit__ingredient')


def _clean(data, user, ingredient_id, exclude_unit_id=None):
    """(name, grams) from a request body, or None when invalid or a duplicate for this food."""
    name, gram = data.get('name'), data.get('gram')
    if not isinstance(name, str) or not 0 < len(name.strip()) <= MAX_NAME or isinstance(gram, bool):
        return None
    try:
        grams = int(Decimal(str(gram)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None
    if not 0 < grams <= MAX_GRAMS:
        return None
    name = name.strip()
    duplicates = _active(user).filter(unit__ingredient_id=ingredient_id, unit__name__iexact=name)
    if exclude_unit_id is not None:
        duplicates = duplicates.exclude(unit_id=exclude_unit_id)
    return None if duplicates.exists() else (name, grams)


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def personal_units(request):
    if request.method == 'GET':
        # ?all=1 adds retired units: old diary entries still need their name and grams.
        units = (_all if request.query_params.get('all') == '1' else _active)(request.user).order_by('unit__ingredient__name', 'unit__name', 'id')
        return Response([_json(p) for p in units])
    ingredient_id = request.data.get('ingredient')
    if not isinstance(ingredient_id, int) or isinstance(ingredient_id, bool):
        return Response({'detail': 'bad_unit'}, status=status.HTTP_400_BAD_REQUEST)
    ingredient = Ingredient.objects.filter(pk=ingredient_id).exclude(source_name=CUSTOM_FOOD_SOURCE).first()
    cleaned = _clean(request.data, request.user, ingredient_id) if ingredient else None
    if cleaned is None:
        return Response({'detail': 'bad_unit'}, status=status.HTTP_400_BAD_REQUEST)
    if _active(request.user).count() >= MAX_UNITS:
        return Response({'detail': 'too_many'}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        unit = IngredientWeightUnit.objects.create(ingredient=ingredient, name=cleaned[0], gram=cleaned[1])
        personal = PersonalUnit.objects.create(user=request.user, unit=unit)
    return Response(_json(personal), status=status.HTTP_201_CREATED)


@api_view(['PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
def personal_unit_detail(request, unit_id):
    personal = get_object_or_404(_active(request.user), unit_id=unit_id)
    if request.method == 'DELETE':
        personal.retired_at = timezone.now()
        personal.save(update_fields=['retired_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)
    cleaned = _clean(request.data, request.user, personal.unit.ingredient_id, exclude_unit_id=unit_id)
    if cleaned is None:
        return Response({'detail': 'bad_unit'}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        unit = IngredientWeightUnit.objects.create(ingredient_id=personal.unit.ingredient_id, name=cleaned[0], gram=cleaned[1])
        personal.retired_at = timezone.now()
        personal.save(update_fields=['retired_at'])
        replacement = PersonalUnit.objects.create(user=request.user, unit=unit)
    return Response(_json(replacement))
