# -*- coding: utf-8 -*-

# S-122 - copying a day as one transaction. The SPA used to create the day, then every slot, slot entry and config
# value as its own request and delete the half-built copy if one failed; a dropped connection mid-way could leave the
# copy behind. Here the copy is all-or-nothing in the database. The rows are cloned straight from the source day (they
# were already valid), so nothing about their values is re-derived, and wger's own models/views are untouched.
from django.db import transaction
from django.db.models import Model
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.manager.models import Day, Routine
from wger.manager.models.abstract_config import AbstractChangeConfig


def clone_alternatives(source_entry, new_entry):
    for pick in source_entry.companion_alternatives.all():
        _clone(pick, slot_entry_id=new_entry.pk)


def _clone(instance: Model, **overrides) -> Model:
    """A new row with every field of `instance` except its primary key, with `overrides` applied (FK ids by attname)."""
    values = {f.attname: getattr(instance, f.attname) for f in instance._meta.concrete_fields if not f.primary_key}
    values.update(overrides)
    return type(instance).objects.create(**values)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def copy_day(request):
    """Copies the caller's own day - slots, entries and every config iteration, with cues and insights - into a new day
    placed right after the source, renumbering the routine's days. Returns the new day's id."""
    day = Day.objects.filter(pk=request.data.get('day'), routine__user=request.user).first()
    if day is None:
        return Response({'detail': 'day_not_found'}, status=status.HTTP_404_NOT_FOUND)
    name = str(request.data.get('name') or day.name).strip()[: Day._meta.get_field('name').max_length]

    config_models = AbstractChangeConfig.__subclasses__()
    with transaction.atomic():
        # One structural write at a time per routine, so two copies cannot interleave their renumbering.
        Routine.objects.select_for_update().get(pk=day.routine_id)
        new_day = _clone(day, name=name)
        for slot in day.slots.order_by('order', 'id'):
            new_slot = _clone(slot, day_id=new_day.pk)
            for entry in slot.entries.order_by('order', 'id'):
                new_entry = _clone(entry, slot_id=new_slot.pk)
                for model in config_models:
                    for config in model.objects.filter(slot_entry_id=entry.pk).order_by('iteration'):
                        _clone(config, slot_entry_id=new_entry.pk)
                clone_alternatives(entry, new_entry)

        days = list(Day.objects.filter(routine_id=day.routine_id).exclude(pk=new_day.pk).order_by('order', 'id'))
        days.insert(next(i for i, d in enumerate(days) if d.pk == day.pk) + 1, new_day)
        for position, d in enumerate(days, start=1):
            if d.order != position:
                Day.objects.filter(pk=d.pk).update(order=position)
        new_day.refresh_from_db()

    return Response({'id': new_day.pk, 'order': new_day.order, 'name': new_day.name}, status=status.HTTP_201_CREATED)
