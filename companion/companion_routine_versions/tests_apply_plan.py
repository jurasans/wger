# -*- coding: utf-8 -*-

# S-122 - applying an edit plan as one transaction: a mixed plan, all-or-nothing on a failure, ownership.
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from wger.companion_ledger.tests_earnings import _reference_data
from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.manager.models import Day, Routine, Slot, SlotEntry
from wger.manager.models.sets_config import SetsConfig

URL = '/api/v2/companion/routine-tools/apply-plan/'


class ApplyPlanTestCase(APITestCase):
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
        self.keep = Day.objects.create(routine=self.routine, order=1, name='Keep', description='', is_rest=False)
        self.drop = Day.objects.create(routine=self.routine, order=2, name='Drop', description='', is_rest=False)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def apply(self, ops, routine=None):
        return self.client.post(URL, {'routine': (routine or self.routine).pk, 'ops': ops}, format='json')

    def new_day_ops(self):
        return [
            {'t': 'createDay', 'key': 'd1', 'subject': 'New day', 'fields': {'name': 'New', 'description': '', 'is_rest': False, 'need_logs_to_advance': False}},
            {'t': 'createSlot', 'key': 's1', 'subject': 'New day slot', 'day': 'd1', 'comment': 'insight'},
            {'t': 'createEntry', 'key': 'e1', 'subject': 'New day entry', 'slot': 's1', 'exercise': self.exercise.pk},
            {
                't': 'createConfig',
                'subject': 'New day sets',
                'type': 'sets',
                'entry': 'e1',
                'fields': {'iteration': 1, 'value': '3', 'operation': 'r', 'step': 'na', 'repeat': False},
            },
        ]

    def test_applies_creates_with_references_updates_orders_and_removals_together(self):
        ops = self.new_day_ops() + [
            {'t': 'updateDay', 'subject': 'Keep', 'id': self.keep.pk, 'fields': {'name': 'Renamed'}, 'before': {'name': 'Keep'}},
            {'t': 'order', 'subject': 'New day', 'kind': 'day', 'ref': 'd1', 'to': 2},
            {'t': 'deleteDay', 'subject': 'Drop', 'id': self.drop.pk},
        ]
        response = self.apply(ops)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['applied'], len(ops))
        self.assertEqual(list(Day.objects.filter(routine=self.routine).order_by('order').values_list('name', flat=True)), ['Renamed', 'New'])
        entry = SlotEntry.objects.get(slot__day__name='New')
        self.assertEqual(entry.exercise_id, self.exercise.pk)
        self.assertEqual(SetsConfig.objects.get(slot_entry=entry).value, 3)
        self.assertEqual(Slot.objects.get(day__name='New').comment, 'insight')

    def test_set_alternatives_stores_picks_on_an_entry_created_in_the_same_plan(self):
        other = Exercise.objects.create(category=self.exercise.category, license=self.exercise.license, license_author='t')
        response = self.apply(self.new_day_ops() + [{'t': 'setAlternatives', 'subject': 'alt', 'entry': 'e1', 'exercises': [other.pk]}])
        self.assertEqual(response.status_code, 200)
        entry = SlotEntry.objects.get(slot__day__name='New')
        self.assertEqual(list(entry.companion_alternatives.values_list('exercise_id', flat=True)), [other.pk])

    def test_a_bad_alternatives_op_rolls_the_whole_plan_back(self):
        ops = self.new_day_ops() + [{'t': 'setAlternatives', 'subject': 'alt', 'entry': 'e1', 'exercises': [self.exercise.pk]}]
        response = self.apply(ops)
        self.assertEqual((response.status_code, response.data['detail']), (400, 'same_exercise'))
        self.assertFalse(SlotEntry.objects.exists())

    def test_one_invalid_write_undoes_everything_and_names_the_failing_item(self):
        ops = self.new_day_ops() + [
            {'t': 'updateDay', 'subject': 'Keep', 'id': self.keep.pk, 'fields': {'name': 'x' * 60}, 'before': {}},
            {'t': 'deleteDay', 'subject': 'Drop', 'id': self.drop.pk},
        ]
        response = self.apply(ops)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['failed'], 'Keep')
        self.assertEqual(list(Day.objects.filter(routine=self.routine).order_by('order').values_list('name', flat=True)), ['Keep', 'Drop'])
        self.assertFalse(Slot.objects.exists())
        self.assertFalse(SlotEntry.objects.exists())

    def test_an_unknown_reference_or_op_fails_cleanly(self):
        self.assertEqual(self.apply([{'t': 'createSlot', 'subject': 's', 'key': 'x', 'day': 'nope', 'comment': ''}]).status_code, 400)
        self.assertEqual(self.apply([{'t': 'explode', 'subject': 'x'}]).status_code, 400)

    def test_someone_elses_routine_or_a_day_outside_the_routine_is_refused_and_nothing_is_written(self):
        theirs = Routine.objects.create(user=self.other, name='T', start='2026-01-01', end='2026-02-01')
        their_day = Day.objects.create(routine=theirs, order=1, name='Theirs', description='', is_rest=False)
        self.assertEqual(self.apply([], routine=theirs).status_code, 404)

        response = self.apply(self.new_day_ops() + [{'t': 'deleteDay', 'subject': 'Theirs', 'id': their_day.pk}])
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Day.objects.filter(pk=their_day.pk).exists())
        self.assertEqual(Day.objects.filter(routine=self.routine).count(), 2)
