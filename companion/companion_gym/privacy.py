# -*- coding: utf-8 -*-

# Keeps a member's custom foods and personal serving units out of everyone else's view of wger's ingredient API.
# Registered as an extra DRF filter backend in settings_companion.py, so wger's own viewsets are never edited: every list
# and detail query on Ingredient / IngredientWeightUnit passes through it.
from django.db.models import Prefetch, Q

from wger.nutrition.models import Ingredient, IngredientWeightUnit

# Marks the hidden backing Ingredient of a custom food (Ingredient.source_name).
CUSTOM_FOOD_SOURCE = 'companion_custom_food'


def visible_units(user, include_retired=False):
    """Units a member may see: wger's own plus their own personal ones (retired ones only for a unit's own detail)."""
    mine = Q(personal__user_id=user.pk if user and user.is_authenticated else None)
    if not include_retired:
        mine &= Q(personal__retired_at__isnull=True)
    return IngredientWeightUnit.objects.filter(Q(personal__isnull=True) | mine)


class HidePrivateFoodsBackend:
    """Custom-food backing ingredients are never listed; units made by other members are never shown.

    Detail reads of a backing ingredient stay open (a diary entry has to resolve its ingredient). A member's retired
    units come back through companion/units/?all=1, which the app merges in to label old diary entries."""

    def filter_queryset(self, request, queryset, view):
        model = queryset.model
        action = getattr(view, 'action', None)
        if model is Ingredient:
            if action == 'list':
                queryset = queryset.exclude(source_name=CUSTOM_FOOD_SOURCE)
            units = visible_units(request.user)
            others = [lookup for lookup in queryset._prefetch_related_lookups if lookup != 'ingredientweightunit_set']
            return queryset.prefetch_related(None).prefetch_related(*others, Prefetch('ingredientweightunit_set', queryset=units))
        if model is IngredientWeightUnit:
            queryset = queryset.filter(pk__in=visible_units(request.user, include_retired=action != 'list').values('pk'))
            if action == 'list':
                queryset = queryset.exclude(ingredient__source_name=CUSTOM_FOOD_SOURCE)
        return queryset
