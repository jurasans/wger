# -*- coding: utf-8 -*-
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from .bootstrap_views import STARTUP_READS
from .tests_earnings import _reference_data

URL = '/api/v2/companion/startup-reads/'


class StartupReadsTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.user = User.objects.create_user('lifter', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_answers_every_read_exactly_as_its_own_endpoint_does(self):
        reads = self.client.get(URL).json()
        self.assertEqual(list(reads), list(STARTUP_READS))
        for path in STARTUP_READS:
            direct = self.client.get(f'/api/v2/{path}')
            self.assertEqual(reads[path]['status'], direct.status_code, path)
            self.assertEqual(reads[path]['body'], direct.json() if direct.content else None, path)

    def test_a_staff_only_read_carries_its_refusal_for_a_member(self):
        self.assertEqual(self.client.get(URL).json()['trainer/members/']['status'], 403)

    def test_needs_a_login(self):
        self.assertEqual(APIClient().get(URL).status_code, 403)
