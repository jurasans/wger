# -*- coding: utf-8 -*-

# wger-companion S-143 - trainers and above may add and edit exercises; plain members may not; delete stays admin-only.
from django.core.management import call_command
from rest_framework.test import APIClient

from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory

from .tests import GymConfigApiTestCase

ADD_URL = '/api/v2/exercise-submission/'


class ExerciseContributionPermissionTestCase(GymConfigApiTestCase):
    def setUp(self):
        super().setUp()
        call_command('loaddata', 'languages', 'licenses', verbosity=0)
        self.category = ExerciseCategory.objects.create(name='Arms')

    def payload(self, name='Trainer curl'):
        return {
            'category': self.category.id,
            'license': License.objects.first().id,
            'license_author': 'tester',
            'translations': [{'name': name, 'description_source': 'Stand upright, hold the bar with an underhand grip and curl it up towards your shoulders.', 'language': 2, 'license_author': 'tester'}],
        }

    def submit(self, user):
        return self.as_user(user).post(ADD_URL, self.payload(f'{user.username} curl'), format='json')

    def test_trainer_and_manager_can_submit(self):
        self.assertEqual(self.submit(self.trainer).status_code, 201)
        self.assertEqual(self.submit(self.manager).status_code, 201)

    def test_new_member_cannot_submit(self):
        self.assertEqual(self.submit(self.member).status_code, 403)

    def test_trainer_can_edit_but_not_delete(self):
        exercise_id = self.submit(self.trainer).json()['id']
        client = self.as_user(self.trainer)
        self.assertEqual(client.patch(f'/api/v2/exercise/{exercise_id}/', {'license_author': 'edited'}, format='json').status_code, 200)
        self.assertEqual(client.delete(f'/api/v2/exercise/{exercise_id}/').status_code, 403)
        self.assertTrue(Exercise.objects.filter(pk=exercise_id).exists())

    def test_role_probe_reports_the_ability(self):
        flags = {name: self.as_user(user).get('/api/v2/instance/role/').json() for name, user in [('trainer', self.trainer), ('member', self.member)]}
        self.assertTrue(flags['trainer']['can_contribute_exercises'])
        self.assertFalse(flags['trainer']['can_delete_exercises'])
        self.assertFalse(flags['member']['can_contribute_exercises'])
