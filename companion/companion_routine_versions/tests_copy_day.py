# -*- coding: utf-8 -*-

# S-122 - copy-day as one transaction: fidelity, placement, atomicity, ownership.
from unittest import mock

from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from wger.companion_ledger.tests_earnings import _reference_data
from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.manager.models import Day, Routine, Slot, SlotEntry
from wger.manager.models.abstract_config import AbstractChangeConfig

from . import copy_views
from .models import SlotEntryAlternative

URL = '/api/v2/companion/routine-tools/copy-day/'


class CopyDayTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        self.exercise = Exercise.objects.create(
            category=ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms'),
            license=license,
            license_author='t',
        )
        self.routine = Routine.objects.create(user=self.user, name='R', start='2026-01-01', end='2026-02-01')
        self.source = Day.objects.create(routine=self.routine, order=1, name='Push', description='d', is_rest=False)
        self.later = Day.objects.create(routine=self.routine, order=2, name='Pull', description='', is_rest=False)
        self.slot = Slot.objects.create(day=self.source, order=1, comment='insight')
        self.entry = SlotEntry.objects.create(
            slot=self.slot, order=1, exercise=self.exercise, type='dropset', comment='cue', repetition_unit_id=3, weight_unit_id=2
        )
        self.config_model = AbstractChangeConfig.__subclasses__()[0]
        self.config_model.objects.create(slot_entry=self.entry, iteration=1, value=8)
        self.config_model.objects.create(slot_entry=self.entry, iteration=2, value=4, operation='r', step='abs')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def copy(self, **body):
        return self.client.post(URL, {'day': self.source.pk, 'name': 'Push (copy)', **body}, format='json')

    def test_copies_slots_entries_cues_units_and_every_config_iteration(self):
        response = self.copy()
        self.assertEqual(response.status_code, 201)
        new_day = Day.objects.get(pk=response.data['id'])
        self.assertEqual((new_day.name, new_day.description, new_day.routine_id), ('Push (copy)', 'd', self.routine.pk))
        new_slot = Slot.objects.get(day=new_day)
        self.assertEqual(new_slot.comment, 'insight')
        new_entry = SlotEntry.objects.get(slot=new_slot)
        self.assertEqual((new_entry.exercise_id, new_entry.type, new_entry.comment), (self.exercise.pk, 'dropset', 'cue'))
        self.assertEqual((new_entry.repetition_unit_id, new_entry.weight_unit_id), (3, 2))
        self.assertEqual(
            list(self.config_model.objects.filter(slot_entry=new_entry).order_by('iteration').values_list('iteration', 'value')),
            list(self.config_model.objects.filter(slot_entry=self.entry).order_by('iteration').values_list('iteration', 'value')),
        )
        # the source is untouched
        self.assertEqual(Slot.objects.filter(day=self.source).count(), 1)

    def test_alternatives_are_copied_in_order_and_the_source_keeps_its_own(self):
        other = Exercise.objects.create(category=self.exercise.category, license=self.exercise.license, license_author='t')
        SlotEntryAlternative.objects.create(slot_entry=self.entry, exercise=other, order=1)
        SlotEntryAlternative.objects.create(slot_entry=self.entry, exercise=self.exercise, order=2)
        new_entry = SlotEntry.objects.get(slot__day_id=self.copy().data['id'])
        self.assertEqual(list(new_entry.companion_alternatives.values_list('exercise_id', flat=True)), [other.pk, self.exercise.pk])
        self.assertEqual(self.entry.companion_alternatives.count(), 2)

    def test_places_the_copy_right_after_the_source_and_renumbers_the_later_days(self):
        new_id = self.copy().data['id']
        orders = list(Day.objects.filter(routine=self.routine).order_by('order').values_list('pk', 'order'))
        self.assertEqual(orders, [(self.source.pk, 1), (new_id, 2), (self.later.pk, 3)])

    def test_a_rest_day_is_copied_without_slots(self):
        self.source.is_rest = True
        self.source.save()
        response = self.copy()
        self.assertEqual(response.status_code, 201)
        self.assertTrue(Day.objects.get(pk=response.data['id']).is_rest)
        self.assertFalse(Slot.objects.filter(day_id=response.data['id']).exists())

    def test_a_failure_part_way_leaves_nothing_behind(self):
        real = copy_views._clone
        calls = {'n': 0}

        def flaky(instance, **overrides):
            calls['n'] += 1
            if calls['n'] == 3:
                raise RuntimeError('boom')
            return real(instance, **overrides)

        client = APIClient(raise_request_exception=False)
        client.force_authenticate(self.user)
        with mock.patch.object(copy_views, '_clone', flaky):
            response = client.post(URL, {'day': self.source.pk, 'name': 'x'}, format='json')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(Day.objects.filter(routine=self.routine).count(), 2)
        self.assertEqual(Slot.objects.count(), 1)
        self.assertEqual(SlotEntry.objects.count(), 1)
        self.assertEqual(list(Day.objects.order_by('order').values_list('order', flat=True)), [1, 2])

    def test_someone_elses_day_is_refused(self):
        theirs = Routine.objects.create(user=self.other, name='T', start='2026-01-01', end='2026-02-01')
        day = Day.objects.create(routine=theirs, order=1, name='x', description='', is_rest=False)
        response = self.client.post(URL, {'day': day.pk, 'name': 'x'}, format='json')
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Day.objects.filter(routine=theirs).count(), 1)


class CooldownTypeTestCase(CopyDayTestCase):
    def test_a_slot_entry_can_be_set_to_the_cooldown_type_and_round_trips(self):
        url = f'/api/v2/slot-entry/{self.entry.pk}/'
        self.assertEqual(self.client.patch(url, {'type': 'cooldown'}, format='json').status_code, 200)
        self.assertEqual(self.client.get(url).json()['type'], 'cooldown')
        self.assertEqual(self.client.patch(url, {'type': 'nonsense'}, format='json').status_code, 400)

    def test_copying_a_day_keeps_cooldown_entries(self):
        SlotEntry.objects.filter(pk=self.entry.pk).update(type='cooldown')
        new_day = Day.objects.get(pk=self.copy().data['id'])
        self.assertEqual(SlotEntry.objects.get(slot__day=new_day).type, 'cooldown')
