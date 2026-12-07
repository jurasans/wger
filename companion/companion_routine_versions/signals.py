# -*- coding: utf-8 -*-

# S-135 - bump the per-routine revision counter whenever a routine, day, slot, entry or config row is saved or deleted.
# Connected from apps.ready(); wger's own models are only observed, never changed.
from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, transaction
from django.db.models import F
from django.db.models.signals import post_delete, post_save

from wger.manager.models import Day, Routine, Slot, SlotEntry
from wger.manager.models.abstract_config import AbstractChangeConfig

from .models import RoutineRevision, SlotEntryAlternative


def _routine_id(instance):
    """The owning routine, or None when an ancestor is already gone (rows deleted by a cascade; the cascade's root row
    reports the change itself)."""
    try:
        if isinstance(instance, Routine):
            return instance.pk
        if isinstance(instance, Day):
            return instance.routine_id
        if isinstance(instance, Slot):
            return instance.day.routine_id
        if isinstance(instance, SlotEntry):
            return instance.slot.day.routine_id
        return instance.slot_entry.slot.day.routine_id
    except ObjectDoesNotExist:
        return None


def bump_revision(routine_id):
    if RoutineRevision.objects.filter(routine_id=routine_id).update(number=F('number') + 1):
        return
    try:
        with transaction.atomic():
            RoutineRevision.objects.create(routine_id=routine_id, number=1)
    except IntegrityError:
        RoutineRevision.objects.filter(routine_id=routine_id).update(number=F('number') + 1)


def _on_change(sender, instance, **kwargs):
    if kwargs.get('raw'):
        return
    routine_id = _routine_id(instance)
    if routine_id is not None:
        bump_revision(routine_id)


def connect():
    for model in (Routine, Day, Slot, SlotEntry, *AbstractChangeConfig.__subclasses__(), SlotEntryAlternative):
        post_save.connect(_on_change, sender=model, dispatch_uid=f'routine_revision_save_{model.__name__}')
        post_delete.connect(_on_change, sender=model, dispatch_uid=f'routine_revision_delete_{model.__name__}')
