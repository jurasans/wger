# -*- coding: utf-8 -*-

# wger-companion S-141 - the streak warning and the trainer-changed-your-routine trigger.
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from wger.companion_ledger.economy import effective_economy
from wger.companion_ledger.models import EarnedSession
from wger.companion_routine_versions import views as version_views
from wger.core.models import Language
from wger.manager.models import WorkoutSession

from . import service, streak_risk, tasks
from .models import PushSent, PushSubscription


class StreakRiskTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.user = User.objects.create_user('runner', password='x')
        self.grace = effective_economy(None)['streak']['grace_rest_days']
        self.today = datetime(2026, 3, 10, tzinfo=dt_timezone.utc).date()

    def session_on(self, day):
        start = datetime(day.year, day.month, day.day, 9, tzinfo=dt_timezone.utc)
        session = WorkoutSession.objects.create(user=self.user, datetime_start=start, datetime_end=start + timedelta(hours=1))
        EarnedSession.objects.update_or_create(session=session, defaults={'user': self.user, 'session_date': day.isoformat(), 'copper': 1})

    def at(self, hour):
        return datetime(self.today.year, self.today.month, self.today.day, hour, 30, tzinfo=dt_timezone.utc)

    def train_until_last_safe_day(self):
        last = self.today - timedelta(days=self.grace + 1)
        self.session_on(last)
        self.session_on(last - timedelta(days=1))

    def test_warns_in_the_last_hours_of_the_last_safe_day(self):
        self.train_until_last_safe_day()
        with self.settings(TIME_ZONE='UTC'):
            risk = streak_risk.streak_at_risk(self.user, self.at(22))
        self.assertEqual(risk['streak'], 2)
        self.assertEqual(risk['day'], self.today.isoformat())

    def test_stays_quiet_earlier_in_the_day_before_the_last_safe_day_and_for_short_streaks(self):
        self.train_until_last_safe_day()
        with self.settings(TIME_ZONE='UTC'):
            self.assertIsNone(streak_risk.streak_at_risk(self.user, self.at(12)))
            self.assertIsNone(streak_risk.streak_at_risk(self.user, self.at(22) - timedelta(days=1)))
        EarnedSession.objects.filter(user=self.user).order_by('session_date').first().delete()
        with self.settings(TIME_ZONE='UTC'):
            self.assertIsNone(streak_risk.streak_at_risk(self.user, self.at(22)))

    def test_no_warning_after_training_today_or_with_no_history(self):
        with self.settings(TIME_ZONE='UTC'):
            self.assertIsNone(streak_risk.streak_at_risk(self.user, self.at(22)))
        self.train_until_last_safe_day()
        self.session_on(self.today)
        with self.settings(TIME_ZONE='UTC'):
            self.assertIsNone(streak_risk.streak_at_risk(self.user, self.at(22)))

    def test_the_task_warns_once_per_day_and_only_users_with_a_device(self):
        self.train_until_last_safe_day()
        PushSubscription.objects.create(user=self.user, endpoint='https://push.example.com/1', p256dh='x', auth='y')
        with self.settings(TIME_ZONE='UTC'), mock.patch('django.utils.timezone.now', return_value=self.at(22)), mock.patch.object(service, 'notify', return_value=1) as notify:
            self.assertEqual(tasks.send_streak_warnings(), 1)
            self.assertEqual(tasks.send_streak_warnings(), 0)
        self.assertEqual(notify.call_count, 1)
        self.assertEqual(notify.call_args.args[1], 'streak_risk')
        self.assertTrue(PushSent.objects.filter(user=self.user, kind='streak_risk', key=self.today.isoformat()).exists())


class RoutineChangedTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.member = User.objects.create_user('member', password='x')
        self.coach = User.objects.create_user('coach', password='x', first_name='Dana', last_name='Coach')

    def test_one_notification_per_routine_per_bucket_naming_the_coach(self):
        with mock.patch.object(service, 'notify_later') as later:
            version_views._tell_owner(self.member, self.coach, 7)
            version_views._tell_owner(self.member, self.coach, 7)
            version_views._tell_owner(self.member, self.coach, 8)
        self.assertEqual(later.call_count, 2)
        args = later.call_args_list[0].args
        self.assertEqual((args[0], args[1], args[4]), (self.member, 'routine_changed', '/go/edit_routine?id=7'))
        self.assertIn('Dana Coach', args[3])
