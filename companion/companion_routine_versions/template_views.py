# -*- coding: utf-8 -*-

# S-160 - checking a routine template out. Templates (is_template routines) are hidden from the app's own routine lists;
# this lists the ones the caller may read (public ones and their own) with a read-only outline, and copies one into the
# caller's account as a new, ordinary routine in one transaction. The rows are cloned from the template exactly as
# copy_day clones a day, and the template itself is never written to.
import datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.manager.models import Routine
from wger.manager.models.abstract_config import AbstractChangeConfig

from .copy_views import _clone, clone_alternatives

NAME_MAX = Routine._meta.get_field('name').max_length


def _readable(user):
    return Routine.objects.filter(is_template=True).filter(Q(is_public=True) | Q(user=user))


def _outline(template: Routine) -> dict:
    owner = template.user
    return {
        'id': template.pk,
        'name': template.name,
        'description': template.description,
        'owner': owner.get_full_name() or owner.username,
        'mine': False,
        'days': [
            {
                'name': day.name,
                'is_rest': day.is_rest,
                'exercises': list(dict.fromkeys(entry.exercise_id for slot in day.slots.all() for entry in slot.entries.all())),
            }
            for day in template.days.order_by('order', 'id').prefetch_related('slots__entries')
        ],
    }


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def templates(request):
    """Every template the caller may read, each with its days and the exercise ids of every day."""
    rows = []
    for template in _readable(request.user).select_related('user').order_by('name', 'id'):
        outline = _outline(template)
        outline['mine'] = template.user_id == request.user.pk
        rows.append(outline)
    return Response(rows)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def copy_template(request, template_id):
    """Copies a readable template - days, slots, entries and every config iteration - into a new routine for the caller,
    named after the template and starting today with the template's own duration. Returns the new routine's id."""
    template = _readable(request.user).filter(pk=template_id).first()
    if template is None:
        return Response({'detail': 'template_not_found'}, status=status.HTTP_404_NOT_FOUND)

    today = timezone.localdate()
    length = max(0, (template.end - template.start).days)
    config_models = AbstractChangeConfig.__subclasses__()
    with transaction.atomic():
        routine = _clone(
            template,
            user_id=request.user.pk,
            name=template.name[:NAME_MAX],
            is_template=False,
            is_public=False,
            start=today,
            end=today + datetime.timedelta(days=length),
        )
        for day in template.days.order_by('order', 'id'):
            new_day = _clone(day, routine_id=routine.pk)
            for slot in day.slots.order_by('order', 'id'):
                new_slot = _clone(slot, day_id=new_day.pk)
                for entry in slot.entries.order_by('order', 'id'):
                    new_entry = _clone(entry, slot_id=new_slot.pk)
                    for model in config_models:
                        for config in model.objects.filter(slot_entry_id=entry.pk).order_by('iteration'):
                            _clone(config, slot_entry_id=new_entry.pk)
                    clone_alternatives(entry, new_entry)
    return Response({'id': routine.pk, 'name': routine.name}, status=status.HTTP_201_CREATED)
