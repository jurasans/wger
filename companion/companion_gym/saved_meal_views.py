# -*- coding: utf-8 -*-

# S-167 - a member's saved meals: a named list of foods to log in one tap. Per user; the app writes the diary entries
# itself when one is logged, so nothing here touches wger's nutrition diary.
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.nutrition.models import Ingredient

from .models import SavedMeal, SavedMealItem

MAX_MEALS = 100
MAX_ITEMS = 40
MAX_AMOUNT = Decimal('99999')


def _json(meal: SavedMeal) -> dict:
    return {
        'id': meal.id,
        'name': meal.name,
        'items': [{'ingredient': i.ingredient_id, 'amount': format(i.amount.normalize(), 'f'), 'weight_unit': i.weight_unit} for i in meal.items.all()],
    }


def _clean(data):
    """(name, items) from a request body, or None when it is not a valid saved meal."""
    name = data.get('name')
    items = data.get('items')
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 60:
        return None
    if not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
        return None
    cleaned = []
    for item in items:
        if not isinstance(item, dict):
            return None
        try:
            amount = Decimal(str(item.get('amount')))
        except InvalidOperation:
            return None
        unit = item.get('weight_unit')
        if not isinstance(item.get('ingredient'), int) or not 0 < amount <= MAX_AMOUNT or not (unit is None or isinstance(unit, int)):
            return None
        cleaned.append((item['ingredient'], amount, unit))
    if Ingredient.objects.filter(pk__in={c[0] for c in cleaned}).count() != len({c[0] for c in cleaned}):
        return None
    return name.strip(), cleaned


def _write(meal: SavedMeal, name, items):
    meal.name = name
    meal.save()
    meal.items.all().delete()
    SavedMealItem.objects.bulk_create(
        [SavedMealItem(meal=meal, ingredient_id=ingredient, amount=amount, weight_unit=unit, order=position) for position, (ingredient, amount, unit) in enumerate(items)]
    )


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def saved_meals(request):
    if request.method == 'GET':
        meals = SavedMeal.objects.filter(user=request.user).prefetch_related('items')
        return Response([_json(m) for m in meals])
    cleaned = _clean(request.data)
    if cleaned is None:
        return Response({'detail': 'bad_meal'}, status=status.HTTP_400_BAD_REQUEST)
    if SavedMeal.objects.filter(user=request.user).count() >= MAX_MEALS:
        return Response({'detail': 'too_many'}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        meal = SavedMeal(user=request.user)
        _write(meal, *cleaned)
    return Response(_json(meal), status=status.HTTP_201_CREATED)


@api_view(['PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
def saved_meal_detail(request, meal_id):
    meal = get_object_or_404(SavedMeal, pk=meal_id, user=request.user)
    if request.method == 'DELETE':
        meal.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    cleaned = _clean(request.data)
    if cleaned is None:
        return Response({'detail': 'bad_meal'}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        _write(meal, *cleaned)
    return Response(_json(meal))
