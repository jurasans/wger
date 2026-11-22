# -*- coding: utf-8 -*-

# The per-session coins read: the caller's own EarnedSession rows, newest first (trainer mode swaps in the member's token).
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from wger.manager.models import WorkoutSession

from .models import EarnedSession
from .tests_earnings import _reference_data

URL = '/api/v2/ledger/earned-sessions/'


class EarnedSessionsTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def earn(self, user, day, copper):
        session = WorkoutSession.objects.create(user=user, datetime_start=timezone.now(), impression='2')
        EarnedSession.objects.create(
            session=session, user=user, session_date=day, copper=copper, lines=[{'key': 'session_complete', 'copper': copper}], streak_length=2
        )
        return session

    def test_requires_authentication(self):
        self.assertEqual(APIClient().get(URL).status_code, 403)

    def test_only_the_callers_own_rows_newest_first_with_their_shape(self):
        older = self.earn(self.user, '2026-05-01', 120)
        newer = self.earn(self.user, '2026-05-03', 340)
        self.earn(self.other, '2026-05-02', 999)
        rows = self.client.get(URL).data
        self.assertEqual([r['session'] for r in rows], [newer.pk, older.pk])
        self.assertEqual(
            rows[0],
            {'session': newer.pk, 'session_date': '2026-05-03', 'copper': 340, 'lines': [{'key': 'session_complete', 'copper': 340}], 'streak_length': 2},
        )

    def test_since_keeps_that_day_and_later(self):
        self.earn(self.user, '2026-04-30', 10)
        kept = self.earn(self.user, '2026-05-01', 20)
        rows = self.client.get(URL, {'since': '2026-05-01'}).data
        self.assertEqual([r['session'] for r in rows], [kept.pk])

    def test_a_user_with_no_earnings_gets_an_empty_list(self):
        self.assertEqual(self.client.get(URL).data, [])
