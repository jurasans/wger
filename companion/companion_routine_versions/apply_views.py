# -*- coding: utf-8 -*-

# S-122 - applying a routine edit plan (YAML apply, import, version restore) as one transaction. The SPA diffs the YAML
# against the live routine and produces an ordered list of flat writes; it used to run them one request at a time and
# undo them by hand when one failed, which left stray rows when the undo failed too. Here the same list is executed
# in a single database transaction, through wger's own serializers (so values are validated exactly as the normal API
# does): a failure anywhere leaves the routine untouched. Only the caller's own routine can be changed.
from django.db import transaction
from django.db.models import Max
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.manager.api.serializers import (
    DaySerializer,
    MaxRepetitionsConfigSerializer,
    MaxRestConfigSerializer,
    MaxRiRConfigSerializer,
    MaxSetNrConfigSerializer,
    MaxWeightConfigSerializer,
    RepetitionsConfigSerializer,
    RestConfigSerializer,
    RiRConfigSerializer,
    RoutineSerializer,
    SetNrConfigSerializer,
    SlotEntrySerializer,
    SlotSerializer,
    WeightConfigSerializer,
)
from wger.manager.models import Day, Routine, Slot, SlotEntry

from .alternatives_views import InvalidAlternatives, replace_alternatives

MAX_OPS = 2000
CONFIG_SERIALIZERS = {
    'sets': SetNrConfigSerializer,
    'max_sets': MaxSetNrConfigSerializer,
    'weight': WeightConfigSerializer,
    'max_weight': MaxWeightConfigSerializer,
    'repetitions': RepetitionsConfigSerializer,
    'max_repetitions': MaxRepetitionsConfigSerializer,
    'rir': RiRConfigSerializer,
    'max_rir': MaxRiRConfigSerializer,
    'rest': RestConfigSerializer,
    'max_rest': MaxRestConfigSerializer,
}
ORDERED = {'day': (Day, DaySerializer), 'slot': (Slot, SlotSerializer), 'slot-entry': (SlotEntry, SlotEntrySerializer)}


class PlanFailed(Exception):
    def __init__(self, subject, detail, code=status.HTTP_400_BAD_REQUEST):
        super().__init__(str(detail))
        self.subject = subject
        self.detail = detail
        self.code = code


def _save(serializer):
    serializer.is_valid(raise_exception=True)
    return serializer.save()


def _next_order(queryset):
    return (queryset.aggregate(top=Max('order'))['top'] or 0) + 1


class Executor:
    def __init__(self, routine, request):
        self.routine = routine
        self.context = {'request': request}
        self.keys = {}

    def ref(self, value):
        if isinstance(value, str):
            if value not in self.keys:
                raise PlanFailed(value, 'unknown_reference')
            return self.keys[value]
        return value

    def day(self, pk):
        return Day.objects.filter(pk=self.ref(pk), routine=self.routine).first() or self._missing('day')

    def slot(self, pk):
        return Slot.objects.filter(pk=self.ref(pk), day__routine=self.routine).first() or self._missing('slot')

    def entry(self, pk):
        return SlotEntry.objects.filter(pk=self.ref(pk), slot__day__routine=self.routine).first() or self._missing('entry')

    @staticmethod
    def _missing(what):
        raise PlanFailed(what, f'{what}_not_in_routine', status.HTTP_404_NOT_FOUND)

    def config(self, kind, pk):
        serializer = CONFIG_SERIALIZERS.get(kind)
        if serializer is None:
            raise PlanFailed(str(kind), 'unknown_config_type')
        model = serializer.Meta.model
        found = model.objects.filter(pk=pk, slot_entry__slot__day__routine=self.routine).first()
        return (found, serializer) if found else self._missing('config')

    def run(self, op):
        kind = op.get('t')
        if kind == 'routine':
            _save(RoutineSerializer(self.routine, data=op['fields'], partial=True, context=self.context))
        elif kind == 'createDay':
            fields = {'description': '', 'is_rest': False, **op['fields']}
            data = {'routine': self.routine.pk, 'order': _next_order(Day.objects.filter(routine=self.routine)), **fields}
            self.keys[op['key']] = _save(DaySerializer(data=data, context=self.context)).pk
        elif kind == 'updateDay':
            _save(DaySerializer(self.day(op['id']), data=op['fields'], partial=True, context=self.context))
        elif kind == 'createSlot':
            day = self.day(op['day'])
            data = {'day': day.pk, 'order': _next_order(Slot.objects.filter(day=day)), 'comment': op.get('comment', '')}
            self.keys[op['key']] = _save(SlotSerializer(data=data, context=self.context)).pk
        elif kind == 'updateSlot':
            _save(SlotSerializer(self.slot(op['id']), data={'comment': op['comment']}, partial=True, context=self.context))
        elif kind == 'moveSlot':
            _save(SlotSerializer(self.slot(op['id']), data={'day': self.day(op['day']).pk}, partial=True, context=self.context))
        elif kind == 'createEntry':
            slot = self.slot(op['slot'])
            data = {
                'slot': slot.pk,
                'order': _next_order(SlotEntry.objects.filter(slot=slot)),
                'exercise': op['exercise'],
                'type': 'normal',
                'comment': '',
            }
            self.keys[op['key']] = _save(SlotEntrySerializer(data=data, context=self.context)).pk
        elif kind == 'updateEntry':
            _save(SlotEntrySerializer(self.entry(op['id']), data=op['fields'], partial=True, context=self.context))
        elif kind == 'moveEntry':
            _save(SlotEntrySerializer(self.entry(op['id']), data={'slot': self.slot(op['slot']).pk}, partial=True, context=self.context))
        elif kind == 'createConfig':
            serializer = CONFIG_SERIALIZERS.get(op['type'])
            if serializer is None:
                raise PlanFailed(str(op['type']), 'unknown_config_type')
            data = {'slot_entry': self.entry(op['entry']).pk, **op['fields']}
            _save(serializer(data=data, context=self.context))
        elif kind == 'updateConfig':
            found, serializer = self.config(op['type'], op['id'])
            _save(serializer(found, data=op['fields'], partial=True, context=self.context))
        elif kind == 'deleteConfig':
            found, _ = self.config(op['type'], op['id'])
            found.delete()
        elif kind == 'setAlternatives':
            try:
                replace_alternatives(self.entry(op['entry']), op['exercises'])
            except InvalidAlternatives as failure:
                raise PlanFailed('alternatives', failure.code)
        elif kind == 'order':
            model, serializer = ORDERED[op['kind']]
            lookup = {'day': self.day, 'slot': self.slot, 'slot-entry': self.entry}[op['kind']]
            _save(serializer(lookup(op['ref']), data={'order': op['to']}, partial=True, context=self.context))
        elif kind == 'deleteDay':
            self.day(op['id']).delete()
        elif kind == 'deleteSlot':
            self.slot(op['id']).delete()
        elif kind == 'deleteEntry':
            self.entry(op['id']).delete()
        else:
            raise PlanFailed(str(kind), 'unknown_op')


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def apply_plan(request):
    """Executes `ops` (the SPA's edit plan, in order) against the caller's own `routine` in one transaction."""
    ops = request.data.get('ops')
    if not isinstance(ops, list) or len(ops) > MAX_OPS:
        return Response({'detail': 'ops_invalid'}, status=status.HTTP_400_BAD_REQUEST)
    routine = Routine.objects.filter(pk=request.data.get('routine'), user=request.user).first()
    if routine is None:
        return Response({'detail': 'routine_not_found'}, status=status.HTTP_404_NOT_FOUND)

    try:
        with transaction.atomic():
            Routine.objects.select_for_update().get(pk=routine.pk)
            executor = Executor(routine, request)
            for op in ops:
                subject = str(op.get('subject', op.get('t', '?')))
                try:
                    executor.run(op)
                except PlanFailed as failure:
                    failure.subject = subject
                    raise
                except ValidationError as error:
                    raise PlanFailed(subject, error.detail)
                except (KeyError, TypeError) as error:
                    raise PlanFailed(subject, f'invalid_op: {error}')
    except PlanFailed as failure:
        return Response({'detail': failure.detail, 'failed': failure.subject}, status=failure.code)
    return Response({'applied': len(ops)})
