# -*- coding: utf-8 -*-

# wger-companion S-162 - exercise video links.
from django.contrib.auth.models import Permission, User
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language, License
from wger.exercises.models import Exercise, ExerciseCategory

from .models import ExerciseVideoLink

URL = '/api/v2/companion/exercise-video-links/'


class ExerciseVideoLinkTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        category = ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms')
        self.exercise = Exercise.objects.create(category=category, license=license, license_author='t')
        self.member = User.objects.create_user('member', password='x')
        self.contributor = User.objects.create_user('contributor', password='x')
        self.contributor.user_permissions.add(Permission.objects.get(codename='add_exercise'))
        self.admin = User.objects.create_user('admin', password='x')
        self.admin.user_permissions.add(Permission.objects.get(codename='delete_exercise'))

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_anyone_signed_in_lists_the_links_of_an_exercise(self):
        ExerciseVideoLink.objects.create(exercise=self.exercise, url='https://youtu.be/abc')
        rows = self.as_user(self.member).get(URL, {'exercise': self.exercise.pk}).data
        self.assertEqual([r['url'] for r in rows], ['https://youtu.be/abc'])
        self.assertEqual(self.client.get(URL, {'exercise': self.exercise.pk}).status_code, 403)
        self.assertEqual(self.as_user(self.member).get(URL).status_code, 400)

    def test_only_contributors_add_and_a_repeat_returns_the_same_link(self):
        body = {'exercise': self.exercise.pk, 'url': 'https://www.youtube.com/watch?v=abc'}
        self.assertEqual(self.as_user(self.member).post(URL, body, format='json').status_code, 403)
        first = self.as_user(self.contributor).post(URL, body, format='json')
        self.assertEqual(first.status_code, 201)
        again = self.as_user(self.contributor).post(URL, body, format='json')
        self.assertEqual(again.data['id'], first.data['id'])
        self.assertEqual(ExerciseVideoLink.objects.count(), 1)
        self.assertEqual(ExerciseVideoLink.objects.get().added_by, self.contributor)

    def test_only_https_links_to_a_real_exercise_are_accepted(self):
        client = self.as_user(self.contributor)
        for url in ('http://youtu.be/abc', 'javascript:alert(1)', 'data:text/html,x', 'youtu.be/abc', '', 5, None):
            self.assertEqual(client.post(URL, {'exercise': self.exercise.pk, 'url': url}, format='json').status_code, 400, url)
        self.assertEqual(client.post(URL, {'exercise': 999999, 'url': 'https://youtu.be/abc'}, format='json').status_code, 400)
        self.assertEqual(ExerciseVideoLink.objects.count(), 0)

    def test_only_exercise_admins_remove_a_link(self):
        link = ExerciseVideoLink.objects.create(exercise=self.exercise, url='https://youtu.be/abc')
        self.assertEqual(self.as_user(self.contributor).delete(f'{URL}{link.pk}/').status_code, 403)
        self.assertEqual(self.as_user(self.admin).delete(f'{URL}{link.pk}/').status_code, 204)
        self.assertEqual(self.as_user(self.admin).delete(f'{URL}{link.pk}/').status_code, 404)

    def test_deleting_the_exercise_removes_its_links(self):
        ExerciseVideoLink.objects.create(exercise=self.exercise, url='https://youtu.be/abc')
        self.exercise.delete()
        self.assertEqual(ExerciseVideoLink.objects.count(), 0)
