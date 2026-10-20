# -*- coding: utf-8 -*-

# wger-companion S-7 - per-user settings store: isolation between users, partial-key merge, validation.
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language

URL = '/api/v2/companion/settings/'


class UserSettingsTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.alice = User.objects.create_user('alice', password='x')
        self.bob = User.objects.create_user('bob', password='x')

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_requires_authentication(self):
        self.assertIn(APIClient().get(URL).status_code, (401, 403))

    def test_empty_until_written(self):
        self.assertEqual(self.as_user(self.alice).get(URL).json(), {'data': {}, 'updated_at': None})

    def test_put_round_trips_and_is_private_to_the_user(self):
        put = self.as_user(self.alice).put(URL, {'data': {'dashboardCards': {'order': ['a']}}}, format='json')
        self.assertEqual(put.status_code, 200)
        got = self.as_user(self.alice).get(URL).json()
        self.assertEqual(got['data'], {'dashboardCards': {'order': ['a']}})
        self.assertIsNotNone(got['updated_at'])
        self.assertEqual(self.as_user(self.bob).get(URL).json()['data'], {})

    def test_put_merges_top_level_keys_and_replaces_a_repeated_one(self):
        client = self.as_user(self.alice)
        client.put(URL, {'data': {'one': 1, 'two': 2}}, format='json')
        client.put(URL, {'data': {'two': 3}}, format='json')
        self.assertEqual(client.get(URL).json()['data'], {'one': 1, 'two': 3})

    def test_rejects_a_non_object_and_an_oversized_payload(self):
        client = self.as_user(self.alice)
        self.assertEqual(client.put(URL, {'data': [1]}, format='json').status_code, 400)
        self.assertEqual(client.put(URL, {'data': {'blob': 'x' * 20000}}, format='json').status_code, 400)
