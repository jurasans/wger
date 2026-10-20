# -*- coding: utf-8 -*-

# wger-companion S-163 - the forgotten open session reminder.
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from wger.core.models import Language, License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.manager.models import WorkoutLog, WorkoutSession

from . import forgotten_session, service, tasks
from .models import PushSent, PushSubscription

NOW = datetime(2026, 3, 10, 20, 0, tzinfo=dt_timezone.utc)


class ForgottenSessionTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.user = User.objects.create_user('forgetful', password='x')
        PushSubscription.objects.create(user=self.user, endpoint='https://push.example.com/1', p256dh='x', auth='y')
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        category = ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms')
        self.exercise = Exercise.objects.create(category=category, license=license, license_author='t')

    def open_session(self, started_hours_ago):
        return WorkoutSession.objects.create(user=self.user, datetime_start=NOW - timedelta(hours=started_hours_ago))

    def run_task(self, now=NOW, delivered=1):
        with mock.patch('django.utils.timezone.now', return_value=now), mock.patch.object(service, 'notify', return_value=delivered) as notify:
            sent = tasks.send_forgotten_session_reminders()
        return sent, notify

    def test_an_open_session_with_nothing_logged_for_three_hours_is_forgotten(self):
        self.open_session(started_hours_ago=3.5)
        found = forgotten_session.forgotten_sessions(self.user, NOW)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['elapsed'], timedelta(hours=3.5))

    def test_a_session_in_progress_is_never_reminded(self):
        session = self.open_session(started_hours_ago=5)
        WorkoutLog.objects.create(user=self.user, session=session, date=NOW - timedelta(minutes=40), repetitions=5, weight=10, exercise=self.exercise)
        self.assertEqual(forgotten_session.forgotten_sessions(self.user, NOW), [])
        self.assertEqual(forgotten_session.forgotten_sessions(self.user, NOW - timedelta(hours=4, minutes=30)), [])

    def test_the_wait_counts_from_the_last_logged_set_not_the_start(self):
        session = self.open_session(started_hours_ago=6)
        WorkoutLog.objects.create(user=self.user, session=session, date=NOW - timedelta(hours=2), repetitions=5, weight=10, exercise=self.exercise)
        self.assertEqual(forgotten_session.forgotten_sessions(self.user, NOW), [])
        self.assertEqual(len(forgotten_session.forgotten_sessions(self.user, NOW + timedelta(hours=1))), 1)

    def test_ended_young_and_long_abandoned_sessions_are_ignored(self):
        ended = self.open_session(started_hours_ago=8)
        ended.datetime_end = NOW - timedelta(hours=6)
        ended.save()
        self.open_session(started_hours_ago=1)
        self.open_session(started_hours_ago=24 * 5)
        self.assertEqual(forgotten_session.forgotten_sessions(self.user, NOW), [])

    def test_one_reminder_then_one_repeat_after_twelve_hours_then_nothing(self):
        session = self.open_session(started_hours_ago=4)
        sent, notify = self.run_task()
        self.assertEqual(sent, 1)
        self.assertEqual(notify.call_args.args[1], 'session_forgotten')
        self.assertEqual(notify.call_args.args[4], '/go/resume_session')
        self.assertEqual(self.run_task(NOW + timedelta(hours=5))[0], 0)
        PushSent.objects.filter(key=f'{session.pk}:1').update(created_at=NOW)
        self.assertEqual(self.run_task(NOW + timedelta(hours=12, minutes=5))[0], 1)
        self.assertEqual(self.run_task(NOW + timedelta(hours=30))[0], 0)
        self.assertEqual(PushSent.objects.filter(user=self.user, kind='session_forgotten').count(), 2)

    def test_a_reminder_no_device_took_is_retried_on_the_next_run(self):
        self.open_session(started_hours_ago=4)
        self.assertEqual(self.run_task(delivered=0)[0], 0)
        self.assertFalse(PushSent.objects.filter(user=self.user, kind='session_forgotten').exists())
        self.assertEqual(self.run_task(NOW + timedelta(hours=1))[0], 1)

    def test_users_without_a_device_are_skipped(self):
        PushSubscription.objects.all().delete()
        self.open_session(started_hours_ago=4)
        self.assertEqual(self.run_task()[0], 0)

    def test_the_message_names_the_day_and_the_elapsed_time(self):
        title, body = service.message_for(self.user, 'session_forgotten', day='Push day', elapsed='4 h 05 min')
        self.assertEqual(title, 'Did you forget to end your workout?')
        self.assertIn('Push day', body)
        self.assertIn('4 h 05 min', body)
