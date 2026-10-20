# -*- coding: utf-8 -*-

# S-123 - ensure-categories and the same-day measurement upsert.
import datetime
import threading
import uuid

from django.contrib.auth.models import User
from django.db import connection
from django.test import TransactionTestCase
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
