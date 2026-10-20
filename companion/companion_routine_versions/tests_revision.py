# -*- coding: utf-8 -*-

# S-135 - the per-routine revision counter: bumped once per save, readable only by the owner and their trainers, ETag/304.
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from wger.companion_ledger.tests_earnings import _reference_data
from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.gym.models import Gym
from wger.manager.models import Day, Routine, Slot, SlotEntry
from wger.manager.models.abstract_config import AbstractChangeConfig

from .models import RoutineRevision
from .tests import _routine, _user

URL = '/api/v2/companion/routine-tools/revision/'


def _number(routine):
    row = RoutineRevision.objects.filter(routine_id=routine.id).first()
    return row.number if row else 0


class RoutineRevisionTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.gym = Gym.objects.create(name='Home gym')
        self.other_gym = Gym.objects.create(name='Other gym')
        self.alice = _user('alice', self.gym)
        self.bob = _user('bob', self.gym)
        self.trainer = _user('trainer', self.gym, 'gym_trainer')
        self.outside_trainer = _user('outside', self.other_gym, 'gym_trainer')
        self.routine = _routine(self.alice)
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        self.exercise = Exercise.objects.create(
            category=ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms'),
            license=license,
            license_author='t',
        )

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def get(self, user, routine=None):
        return self.as_user(user).get(URL, {'routine': (routine or self.routine).id})

    def assert_bumps_once(self, action):
        before = _number(self.routine)
        result = action()
        self.assertEqual(_number(self.routine), before + 1)
        return result

    def test_a_save_of_a_day_slot_entry_and_config_each_bumps_once(self):
        day = self.assert_bumps_once(lambda: Day.objects.create(routine=self.routine, order=1, name='Push', description='', is_rest=False))
        slot = self.assert_bumps_once(lambda: Slot.objects.create(day=day, order=1, comment=''))
        entry = self.assert_bumps_once(
            lambda: SlotEntry.objects.create(slot=slot, order=1, exercise=self.exercise, type='normal', comment='', repetition_unit_id=1, weight_unit_id=1)
        )
        config_model = AbstractChangeConfig.__subclasses__()[0]
        config = self.assert_bumps_once(lambda: config_model.objects.create(slot_entry=entry, iteration=1, value=8))

        def edit(obj, **fields):
            for k, v in fields.items():
                setattr(obj, k, v)
            obj.save()

        self.assert_bumps_once(lambda: edit(day, name='Pull'))
        self.assert_bumps_once(lambda: edit(slot, comment='cue'))
        self.assert_bumps_once(lambda: edit(entry, comment='x'))
        self.assert_bumps_once(lambda: edit(config, value=10))
        self.assert_bumps_once(config.delete)
        self.assert_bumps_once(entry.delete)

    def test_another_routine_is_not_bumped(self):
        other = _routine(self.bob)
        before = _number(other)
        Day.objects.create(routine=self.routine, order=1, name='Push', description='', is_rest=False)
        self.assertEqual(_number(other), before)

    def test_owner_and_gym_trainer_read_the_revision(self):
        Day.objects.create(routine=self.routine, order=1, name='Push', description='', is_rest=False)
        for who in (self.alice, self.trainer):
            response = self.get(who)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'routine': self.routine.id, 'revision': _number(self.routine)})

    def test_everyone_else_gets_404(self):
        for who in (self.bob, self.outside_trainer):
            self.assertEqual(self.get(who).status_code, 404)
        self.assertEqual(self.as_user(self.alice).get(URL, {'routine': 999999}).status_code, 404)
        self.assertEqual(self.as_user(self.alice).get(URL).status_code, 400)

    def test_matching_etag_returns_304_until_the_routine_changes(self):
        etag = self.get(self.alice)['ETag']
        client = self.as_user(self.alice)
        self.assertEqual(client.get(URL, {'routine': self.routine.id}, HTTP_IF_NONE_MATCH=etag).status_code, 304)
        Day.objects.create(routine=self.routine, order=1, name='Push', description='', is_rest=False)
        changed = client.get(URL, {'routine': self.routine.id}, HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(changed.status_code, 200)
        self.assertNotEqual(changed['ETag'], etag)
