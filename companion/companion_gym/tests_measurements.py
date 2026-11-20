# -*- coding: utf-8 -*-

# S-123 - ensure-categories and the same-day measurement upsert.
import datetime
import threading
import uuid

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from wger.core.models import Language
from wger.measurements.models import Category, Measurement
from wger.measurements.models.measurement import MeasurementSource

ENSURE = '/api/v2/measurement-tools/ensure-categories/'
UPSERT = '/api/v2/measurement-tools/upsert/'
DEFAULTS = [{'name': 'Sleep', 'unit': 'h'}, {'name': 'Mood', 'unit': 'pts'}]


class MeasurementToolsTestCase(TransactionTestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_ensure_creates_only_the_missing_names_and_is_idempotent(self):
        Category.objects.create(user=self.user, name='Sleep', unit='h')
        first = self.client.post(ENSURE, {'categories': DEFAULTS}, format='json')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data['created'], ['Mood'])
        second = self.client.post(ENSURE, {'categories': DEFAULTS}, format='json')
        self.assertEqual(second.data['created'], [])
        self.assertEqual(Category.objects.filter(user=self.user, name__in=['Sleep', 'Mood']).count(), 2)
        self.assertTrue({'Sleep', 'Mood'} <= {c['name'] for c in second.data['categories']})

    def test_ensure_never_touches_another_users_categories(self):
        Category.objects.create(user=self.other, name='Sleep', unit='h')
        self.client.post(ENSURE, {'categories': DEFAULTS}, format='json')
        self.assertEqual(Category.objects.filter(user=self.user, name__in=['Sleep', 'Mood']).count(), 2)
        self.assertEqual(Category.objects.filter(user=self.other, name='Sleep').count(), 1)

    def test_ensure_rejects_bad_input(self):
        self.assertEqual(self.client.post(ENSURE, {}, format='json').status_code, 400)
        self.assertEqual(self.client.post(ENSURE, {'categories': [{'name': '', 'unit': 'x'}]}, format='json').status_code, 400)

    def test_concurrent_ensure_calls_make_each_category_once(self):
        results = []

        def call():
            client = APIClient()
            client.force_authenticate(self.user)
            results.append(client.post(ENSURE, {'categories': DEFAULTS}, format='json').status_code)
            connection.close()

        threads = [threading.Thread(target=call) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results, [200] * 4)
        self.assertEqual(Category.objects.filter(user=self.user, name='Sleep').count(), 1)
        self.assertEqual(Category.objects.filter(user=self.user, name='Mood').count(), 1)

    def test_upsert_creates_then_updates_the_same_day_in_place(self):
        category = Category.objects.create(user=self.user, name='Sleep', unit='h')
        today = timezone.localdate().isoformat()
        created = self.client.post(UPSERT, {'category': str(category.pk), 'value': 7, 'date': today}, format='json')
        self.assertEqual(created.status_code, 201)
        updated = self.client.post(UPSERT, {'category': str(category.pk), 'value': 8, 'date': today}, format='json')
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data['id'], created.data['id'])
        self.assertEqual(Measurement.objects.filter(category=category).count(), 1)
        self.assertEqual(float(Measurement.objects.get(category=category).value), 8.0)

    def test_upsert_collapses_leftover_same_day_duplicates_but_not_other_days_or_synced_rows(self):
        category = Category.objects.create(user=self.user, name='Sleep', unit='h')
        today = timezone.localdate()
        noon = timezone.make_aware(datetime.datetime.combine(today, datetime.time(12)))
        for value in (5, 6):
            Measurement.objects.create(category=category, date=noon, value=value)
        yesterday = Measurement.objects.create(category=category, date=noon - datetime.timedelta(days=1), value=4)
        synced = Measurement.objects.create(
            category=category, date=noon, value=9, source=MeasurementSource.GOOGLE, external_id=uuid.uuid4()
        )
        self.client.post(UPSERT, {'category': str(category.pk), 'value': 7, 'date': today.isoformat()}, format='json')
        today_rows = Measurement.objects.filter(category=category, external_id__isnull=True, date__gte=noon.replace(hour=0), date__lt=noon.replace(hour=0) + datetime.timedelta(days=1))
        self.assertEqual(today_rows.count(), 1)
        self.assertEqual(float(today_rows.get().value), 7.0)
        self.assertTrue(Measurement.objects.filter(pk=yesterday.pk).exists())
        self.assertTrue(Measurement.objects.filter(pk=synced.pk).exists())

    def test_upsert_refuses_someone_elses_category_and_a_bad_date(self):
        theirs = Category.objects.create(user=self.other, name='Sleep', unit='h')
        self.assertEqual(self.client.post(UPSERT, {'category': str(theirs.pk), 'value': 7, 'date': '2026-01-01'}, format='json').status_code, 404)
        mine = Category.objects.create(user=self.user, name='Sleep', unit='h')
        self.assertEqual(self.client.post(UPSERT, {'category': str(mine.pk), 'value': 7, 'date': 'nope'}, format='json').status_code, 400)


HISTORY = '/api/v2/measurement-tools/history/'


class MeasurementHistoryTestCase(TestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.noon = timezone.make_aware(datetime.datetime.combine(timezone.localdate(), datetime.time(12)))

    def _rows(self, category, count):
        for i in range(count):
            Measurement.objects.create(category=category, date=self.noon - datetime.timedelta(days=i), value=i + 1)

    def test_requires_login(self):
        self.assertIn(APIClient().get(HISTORY).status_code, (401, 403))

    def test_returns_every_category_with_its_latest_rows_newest_first(self):
        sleep = Category.objects.create(user=self.user, name='Sleep', unit='h')
        mood = Category.objects.create(user=self.user, name='Mood', unit='pts')
        self._rows(sleep, 5)
        response = self.client.get(HISTORY, {'per_category': 3})
        self.assertEqual(response.status_code, 200)
        by_name = {c['name']: c for c in response.data['categories']}
        self.assertTrue({'Sleep', 'Mood'} <= set(by_name))
        self.assertEqual([float(m['value']) for m in by_name['Sleep']['measurements']], [1.0, 2.0, 3.0])
        self.assertEqual(by_name['Mood']['measurements'], [])
        self.assertEqual(by_name['Sleep']['id'], str(sleep.pk))
        self.assertEqual(by_name['Sleep']['unit'], 'h')
        self.assertTrue({'id', 'category', 'date', 'value', 'notes'} <= set(by_name['Sleep']['measurements'][0]))
        self.assertNotIn('weight', response.data)

    def test_default_is_sixty_and_the_count_is_clamped(self):
        sleep = Category.objects.create(user=self.user, name='Sleep', unit='h')
        self._rows(sleep, 70)
        sizes = lambda params: len([c for c in self.client.get(HISTORY, params).data['categories'] if c['name'] == 'Sleep'][0]['measurements'])
        self.assertEqual(sizes({}), 60)
        self.assertEqual(sizes({'per_category': 0}), 1)
        self.assertEqual(sizes({'per_category': 5000}), 70)
        self.assertEqual(sizes({'per_category': 'x'}), 60)

    def test_only_the_callers_own_data(self):
        theirs = Category.objects.create(user=self.other, name='Sleep', unit='h')
        self._rows(theirs, 2)
        mine = Category.objects.create(user=self.user, name='Mood', unit='pts')
        self._rows(mine, 1)
        response = self.client.get(HISTORY, {'weight': 10})
        names = {c['name'] for c in response.data['categories']}
        self.assertIn('Mood', names)
        self.assertEqual(len(response.data['categories']), len(Category.objects.filter(user=self.user)))
        self.assertEqual(response.data['weight'], [])

    def test_weight_comes_back_newest_first_in_the_weight_entry_shape(self):
        category = Category.get_or_create_body_weight(self.user, unit='kg')
        for i, value in enumerate((80, 81, 82)):
            Measurement.objects.create(category=category, date=self.noon - datetime.timedelta(days=2 - i), value=value)
        response = self.client.get(HISTORY, {'weight': 2})
        self.assertEqual([float(w['weight']) for w in response.data['weight']], [82.0, 81.0])
        self.assertTrue({'id', 'date', 'weight'} <= set(response.data['weight'][0]))

    def test_query_count_does_not_grow_with_the_number_of_categories(self):
        def count():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(HISTORY, {'weight': 5})
            return len(ctx)

        for i in range(2):
            self._rows(Category.objects.create(user=self.user, name=f'A{i}', unit='x'), 3)
        few = count()
        for i in range(10):
            self._rows(Category.objects.create(user=self.user, name=f'B{i}', unit='x'), 3)
        self.assertEqual(count(), few)
