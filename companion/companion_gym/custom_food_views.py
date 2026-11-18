# -*- coding: utf-8 -*-

# A member's custom foods: a named set of ingredients logged as ONE diary item. The diary needs a real wger Ingredient, so
# each save writes a hidden "backing" ingredient with per-100g values computed from the items. Editing makes a new backing
# ingredient (old diary entries keep pointing at the old one); deleting removes only the CustomFood rows.
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.core.models import Language, License
from wger.nutrition.models import Ingredient, IngredientWeightUnit

from .models import CustomFood, CustomFoodItem
from .privacy import CUSTOM_FOOD_SOURCE

MAX_FOODS = 100
MAX_ITEMS = 40
MAX_AMOUNT = Decimal('99999')
MAX_UNITS = 1000
LANGUAGE_ENGLISH = 2
NUTRIENTS = ('protein', 'carbohydrates', 'carbohydrates_sugar', 'fat', 'fat_saturated', 'fiber', 'sodium')
# The widest value the 6-digit, 3-decimal columns hold.
COLUMN_MAX = Decimal('999.999')
QUICK_NUTRIENTS = ('protein', 'carbohydrates', 'fat')
MAX_QUICK_ENERGY = Decimal('99999')
HUNDRED = Decimal(100)


def _q(value: Decimal, places='0.001') -> Decimal:
    return value.quantize(Decimal(places), rounding=ROUND_HALF_UP)


def _item_grams(amount: Decimal, unit) -> Decimal:
    return amount * unit.gram if unit else amount


def _per_100g(rows, basis_grams: Decimal) -> dict:
    """Per-100g values of the whole recipe over `basis_grams`. `rows` are (ingredient, grams); optional nutrients stay
    None when no ingredient has a value for them."""
    totals = {'energy': Decimal(0), **{n: None for n in NUTRIENTS}}
    protein_like = {n: Decimal(0) for n in NUTRIENTS}
    present = set()
    for ingredient, grams in rows:
        factor = grams / HUNDRED
        totals['energy'] += Decimal(ingredient.energy) * factor
        for n in NUTRIENTS:
            value = getattr(ingredient, n)
            if value is not None:
                present.add(n)
                protein_like[n] += Decimal(value) * factor
    scale = HUNDRED / basis_grams
    result = {'energy': int((totals['energy'] * scale).quantize(Decimal(1), rounding=ROUND_HALF_UP))}
    for n in NUTRIENTS:
        result[n] = min(_q(protein_like[n] * scale), COLUMN_MAX) if n in present else None
    return result


def _basis(food_type, unit_count, cooked, rows):
    """(basis grams, grams of one unit or None). A unit's weight is a whole number of grams, so the units basis is
    N x that: a logged unit then carries exactly 1/N of the recipe's nutrition."""
    raw = sum((grams for _, grams in rows), Decimal(0))
    if food_type == 'units':
        unit_grams = max(int((raw / unit_count).quantize(Decimal(1), rounding=ROUND_HALF_UP)), 1)
        return Decimal(unit_grams * unit_count), unit_grams
    return (cooked if cooked is not None else raw), None


def _round(value, places=1):
    return None if value is None else round(float(value), places)


def _block(per_100g: dict, grams: Decimal) -> dict:
    factor = float(grams) / 100
    return {k: _round(float(v) * factor) if v is not None else None for k, v in per_100g.items()}


def _json(food: CustomFood) -> dict:
    backing = food.ingredient
    per_100g = {'energy': backing.energy, **{n: getattr(backing, n) for n in NUTRIENTS}}
    per_100g = {k: (float(v) if v is not None else None) for k, v in per_100g.items()}
    unit = IngredientWeightUnit.objects.filter(pk=food.weight_unit).first() if food.weight_unit else None
    total_grams = food.total_grams
    portion_grams = Decimal(unit.gram) if unit else HUNDRED
    return {
        'id': food.id,
        'name': food.name,
        'portion_type': food.portion_type,
        'unit_name': food.unit_name,
        'unit_count': food.unit_count,
        'cooked_weight_g': format(food.cooked_weight_g.normalize(), 'f') if food.cooked_weight_g is not None else None,
        'ingredient': food.ingredient_id,
        'weight_unit': food.weight_unit,
        'total_grams': float(total_grams),
        'unit_grams': unit.gram if unit else None,
        'per_100g': {k: _round(v, 3) for k, v in per_100g.items()},
        'per_portion': _block(per_100g, portion_grams),
        'total': _block(per_100g, total_grams),
        'items': [{'ingredient': i.ingredient_id, 'amount': format(i.amount.normalize(), 'f'), 'weight_unit': i.weight_unit} for i in food.items.all()],
    }


def _decimal(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def _clean_quick(data):
    """A food typed in directly: a name, the serving's name and one serving's nutrition. One serving is stored as a 100 g
    unit, so the backing ingredient's per-100g values are the serving's own and N servings log as N x that."""
    name = data.get('name')
    raw_name = data.get('unit_name')
    unit_name = 'serving' if raw_name is None else raw_name
    nutrition = data.get('per_serving')
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 60:
        return None
    if not isinstance(unit_name, str) or not 0 < len(unit_name.strip()) <= 40 or not isinstance(nutrition, dict):
        return None
    energy = _decimal(nutrition.get('energy'))
    if energy is None or not 0 < energy <= MAX_QUICK_ENERGY:
        return None
    values = {'energy': int(energy.quantize(Decimal(1), rounding=ROUND_HALF_UP))}
    for n in QUICK_NUTRIENTS:
        raw = nutrition.get(n)
        value = Decimal(0) if raw in (None, '') else _decimal(raw)
        if value is None or not 0 <= value <= COLUMN_MAX:
            return None
        values[n] = _q(value)
    return {
        'name': name.strip(),
        'portion_type': 'units',
        'unit_name': unit_name.strip(),
        'unit_count': 1,
        'cooked': None,
        'items': [],
        'rows': [],
        'values': values,
        'basis': HUNDRED,
        'unit_grams': 100,
    }


def _clean(data, user):
    """A dict of validated fields from a request body, or None when it is not a valid custom food."""
    if data.get('per_serving') is not None:
        return _clean_quick(data)
    name = data.get('name')
    items = data.get('items')
    portion_type = data.get('portion_type')
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 60:
        return None
    if portion_type not in ('grams', 'units'):
        return None
    if not isinstance(items, list) or not 0 < len(items) <= MAX_ITEMS:
        return None

    unit_name, unit_count, cooked = 'serving', 1, None
    if portion_type == 'units':
        raw_name = data.get('unit_name')
        unit_name = 'serving' if raw_name is None else raw_name
        count = data.get('unit_count', 1)
        if not isinstance(unit_name, str) or not 0 < len(unit_name.strip()) <= 40:
            return None
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_UNITS:
            return None
        unit_name, unit_count = unit_name.strip(), count
    elif data.get('cooked_weight_g') not in (None, ''):
        cooked = _decimal(data.get('cooked_weight_g'))
        if cooked is None or not 0 < cooked <= MAX_AMOUNT:
            return None
        cooked = cooked.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if cooked <= 0:
            return None

    cleaned = []
    for item in items:
        if not isinstance(item, dict):
            return None
        amount = _decimal(item.get('amount'))
        unit = item.get('weight_unit')
        if amount is None or not isinstance(item.get('ingredient'), int) or isinstance(item.get('ingredient'), bool):
            return None
        amount = amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if not 0 < amount <= MAX_AMOUNT or not (unit is None or (isinstance(unit, int) and not isinstance(unit, bool))):
            return None
        cleaned.append((item['ingredient'], amount, unit))

    ids = {c[0] for c in cleaned}
    # Custom foods' own backing ingredients are private to their owner and not nestable.
    ingredients = {i.pk: i for i in Ingredient.objects.filter(pk__in=ids).exclude(source_name=CUSTOM_FOOD_SOURCE)}
    if len(ingredients) != len(ids):
        return None
    unit_ids = {c[2] for c in cleaned if c[2] is not None}
    units = {u.pk: u for u in IngredientWeightUnit.objects.filter(pk__in=unit_ids)}
    if len(units) != len(unit_ids):
        return None
    for ingredient, _, unit in cleaned:
        if unit is None:
            continue
        personal = getattr(units[unit], 'personal', None)
        if units[unit].ingredient_id != ingredient or (personal is not None and personal.user_id != user.pk):
            return None

    rows = [(ingredients[i], _item_grams(a, units.get(u))) for i, a, u in cleaned]
    basis, unit_grams = _basis(portion_type, unit_count, cooked, rows)
    if basis <= 0:
        return None
    return {
        'name': name.strip(),
        'portion_type': portion_type,
        'unit_name': unit_name,
        'unit_count': unit_count,
        'cooked': cooked,
        'items': cleaned,
        'rows': rows,
        'basis': basis,
        'unit_grams': unit_grams,
    }


def _write(food: CustomFood, c: dict):
    """Writes a NEW backing ingredient (and unit) and points the food at it; the old one is left for diary history."""
    values = c.get('values') or _per_100g(c['rows'], c['basis'])
    license = License.objects.order_by('id').first() or License.objects.create(full_name='Companion', short_name='Companion', url='https://wger.de')
    language = Language.objects.filter(pk=LANGUAGE_ENGLISH).first() or Language.objects.order_by('id').first()
    backing = Ingredient.objects.create(
        name=c['name'], language=language, license=license, license_author='companion', source_name=CUSTOM_FOOD_SOURCE, **values
    )
    unit = None
    if c['unit_grams']:
        unit = IngredientWeightUnit.objects.create(ingredient=backing, name=c['unit_name'], gram=c['unit_grams'])
    food.name = c['name']
    food.portion_type = c['portion_type']
    food.unit_name = c['unit_name']
    food.unit_count = c['unit_count']
    food.cooked_weight_g = c['cooked']
    food.total_grams = c['basis']
    food.ingredient = backing
    food.weight_unit = unit.pk if unit else None
    food.save()
    food.items.all().delete()
    CustomFoodItem.objects.bulk_create(
        [CustomFoodItem(food=food, ingredient_id=ingredient, amount=amount, weight_unit=unit_id, order=position) for position, (ingredient, amount, unit_id) in enumerate(c['items'])]
    )


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def custom_foods(request):
    if request.method == 'GET':
        foods = CustomFood.objects.filter(user=request.user).select_related('ingredient').prefetch_related('items')
        return Response([_json(f) for f in foods])
    cleaned = _clean(request.data, request.user)
    if cleaned is None:
        return Response({'detail': 'bad_food'}, status=status.HTTP_400_BAD_REQUEST)
    if CustomFood.objects.filter(user=request.user).count() >= MAX_FOODS:
        return Response({'detail': 'too_many'}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        food = CustomFood(user=request.user)
        _write(food, cleaned)
    return Response(_json(food), status=status.HTTP_201_CREATED)


@api_view(['PUT', 'DELETE'])
@permission_classes([IsAuthenticated])
def custom_food_detail(request, food_id):
    food = get_object_or_404(CustomFood, pk=food_id, user=request.user)
    if request.method == 'DELETE':
        food.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
    cleaned = _clean(request.data, request.user)
    if cleaned is None:
        return Response({'detail': 'bad_food'}, status=status.HTTP_400_BAD_REQUEST)
    with transaction.atomic():
        _write(food, cleaned)
    return Response(_json(food))
