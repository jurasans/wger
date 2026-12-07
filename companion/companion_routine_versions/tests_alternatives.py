# -*- coding: utf-8 -*-

# S-207 - per-entry alternative exercises: read, replace, limits, ownership, cascade.
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from wger.companion_ledger.tests_earnings import _reference_data
from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.manager.models import Day, Routine, Slot, SlotEntry

from .models import SlotEntryAlternative

LIST = '/api/v2/companion/routine-tools/alternatives/'


def put_url(entry_id):
    return f'{LIST}{entry_id}/'


class AlternativesTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        category = ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms')
        self.exercises = [Exercise.objects.create(category=category, license=license, license_author='t') for _ in range(6)]
        self.routine = Routine.objects.create(user=self.user, name='R', start='2026-01-01', end='2026-02-01')
        day = Day.objects.create(routine=self.routine, order=1, name='Push', description='', is_rest=False)
        slot = Slot.objects.create(day=day, order=1, comment='')
        self.entry = SlotEntry.objects.create(slot=slot, order=1, exercise=self.exercises[0], type='normal', comment='')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def ids(self, *positions):
        return [self.exercises[i].pk for i in positions]

    def put(self, exercises, entry=None):
        return self.client.put(put_url((entry or self.entry).pk), {'exercises': exercises}, format='json')

    def stored(self):
        return self.client.get(LIST, {'routine': self.routine.pk}).json()

    def test_put_then_get_returns_the_picks_in_order_and_a_second_put_replaces_them(self):
        self.assertEqual(self.put(self.ids(1, 2)).json(), {'exercises': self.ids(1, 2)})
        self.assertEqual(self.stored(), {str(self.entry.pk): self.ids(1, 2)})
        self.put(self.ids(2, 1))
        self.assertEqual(self.stored(), {str(self.entry.pk): self.ids(2, 1)})

    def test_an_empty_list_clears_the_picks(self):
        self.put(self.ids(1))
        self.assertEqual(self.put([]).status_code, 200)
        self.assertEqual(self.stored(), {})

    def test_more_than_four_is_refused_and_nothing_is_stored(self):
        self.put(self.ids(1))
        response = self.put(self.ids(1, 2, 3, 4, 5))
        self.assertEqual((response.status_code, response.json()['detail']), (400, 'too_many'))
        self.assertEqual(self.stored(), {str(self.entry.pk): self.ids(1)})

    def test_the_entrys_own_exercise_is_refused(self):
        response = self.put(self.ids(1, 0))
        self.assertEqual((response.status_code, response.json()['detail']), (400, 'same_exercise'))
        self.assertEqual(SlotEntryAlternative.objects.count(), 0)

    def test_an_unknown_exercise_is_refused(self):
        self.assertEqual(self.put([999999]).json()['detail'], 'unknown_exercise')

    def test_someone_elses_entry_and_routine_are_not_found(self):
        theirs = Routine.objects.create(user=self.other, name='T', start='2026-01-01', end='2026-02-01')
        day = Day.objects.create(routine=theirs, order=1, name='x', description='', is_rest=False)
        entry = SlotEntry.objects.create(slot=Slot.objects.create(day=day, order=1, comment=''), order=1, exercise=self.exercises[0], type='normal', comment='')
        SlotEntryAlternative.objects.create(slot_entry=entry, exercise=self.exercises[1], order=1)
        self.assertEqual(self.put(self.ids(2), entry=entry).status_code, 404)
        self.assertEqual(self.client.get(LIST, {'routine': theirs.pk}).json(), {})
        self.assertEqual(SlotEntryAlternative.objects.filter(slot_entry=entry).count(), 1)

    def test_deleting_the_entry_removes_its_picks(self):
        self.put(self.ids(1, 2))
        self.entry.delete()
        self.assertEqual(SlotEntryAlternative.objects.count(), 0)
