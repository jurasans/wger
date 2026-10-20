# -*- coding: utf-8 -*-

# S-124 - finishing a session as one atomic, idempotent request.
import datetime

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.manager.models import Routine, WorkoutLog, WorkoutSession

from .models import EarnedSession, FinishedRow
from .tests_earnings import _reference_data

URL = '/api/v2/session-finish/'


class SessionFinishTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        self.exercise = Exercise.objects.create(
            category=ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms'),
            license=license,
            license_author='t',
        )
        self.start = timezone.now() - datetime.timedelta(hours=1)
        self.session = WorkoutSession.objects.create(user=self.user, datetime_start=self.start, impression='2')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def set_row(self, key, minutes=5, **extra):
        return {
            'key': key,
            'date': (self.start + datetime.timedelta(minutes=minutes)).isoformat(),
            'exercise': self.exercise.pk,
            'repetitions_unit': 1,
            'repetitions': '10',
            'weight_unit': 1,
            'weight': '20',
            **extra,
        }

    def finish(self, rows, **extra):
        body = {
            'session': str(self.session.pk),
            'logs': rows,
            'end': True,
            'datetime_end': (self.start + datetime.timedelta(minutes=40)).isoformat(),
            **extra,
        }
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(URL, body, format='json')

    def test_writes_every_set_and_ends_the_session_in_one_request_and_accrues_coins(self):
        response = self.finish([self.set_row('a'), self.set_row('b', minutes=10)], notes='felt strong')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r['replayed'] for r in response.data['logs']], [False, False])
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.datetime_end)
        self.assertEqual(self.session.notes, 'felt strong')
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 2)
        self.assertTrue(EarnedSession.objects.filter(session=self.session).exists())

    def test_replaying_the_same_request_returns_the_same_logs_and_writes_nothing_new(self):
        rows = [self.set_row('a'), self.set_row('b', minutes=10)]
        first = self.finish(rows)
        again = self.finish(rows)
        self.assertEqual(again.status_code, 200)
        self.assertEqual([r['id'] for r in again.data['logs']], [r['id'] for r in first.data['logs']])
        self.assertEqual([r['replayed'] for r in again.data['logs']], [True, True])
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 2)
        self.assertEqual(FinishedRow.objects.filter(session=self.session).count(), 2)

    def test_a_replay_with_one_new_set_writes_only_that_set(self):
        self.finish([self.set_row('a')])
        again = self.finish([self.set_row('a'), self.set_row('c', minutes=15)])
        self.assertEqual([r['replayed'] for r in again.data['logs']], [True, False])
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 2)

    def test_a_replayed_row_with_corrected_numbers_updates_its_log_instead_of_adding_a_set(self):
        first = self.finish([self.set_row('a')], end=False)
        corrected = self.finish([self.set_row('a', repetitions='12', weight='25')], end=False)
        self.assertEqual(corrected.data['logs'][0]['id'], first.data['logs'][0]['id'])
        self.assertEqual(corrected.data['logs'][0]['replayed'], True)
        log = WorkoutLog.objects.get(session=self.session)
        self.assertEqual((int(log.repetitions), int(log.weight)), (12, 25))
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 1)

    def test_a_replayed_row_without_a_weight_clears_the_weight(self):
        self.finish([self.set_row('a')], end=False)
        row = self.set_row('a')
        del row['weight'], row['weight_unit']
        self.finish([row], end=False)
        log = WorkoutLog.objects.get(session=self.session)
        self.assertIsNone(log.weight)

    def test_an_identical_replay_does_not_touch_the_log(self):
        self.finish([self.set_row('a')], end=False)
        before = WorkoutLog.objects.get(session=self.session)
        self.finish([self.set_row('a')], end=False)
        after = WorkoutLog.objects.get(session=self.session)
        self.assertEqual((before.pk, before.repetitions, before.weight, before.date), (after.pk, after.repetitions, after.weight, after.date))

    def test_remove_keys_delete_sets_that_were_synced_and_then_un_done_or_deleted(self):
        self.finish([self.set_row('a'), self.set_row('b', minutes=10)], end=False)
        response = self.finish([self.set_row('b', minutes=10)], remove_keys=['a', 'never-synced'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 1)
        self.assertEqual(list(FinishedRow.objects.filter(session=self.session).values_list('row_key', flat=True)), ['b'])

    def test_a_key_sent_as_a_set_is_not_removed_in_the_same_request(self):
        self.finish([self.set_row('a')], end=False)
        self.finish([self.set_row('a')], remove_keys=['a'])
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 1)

    def test_remove_keys_cannot_reach_another_users_sets(self):
        mine = self.finish([self.set_row('a')], end=False)
        other_session = WorkoutSession.objects.create(user=self.other, datetime_start=self.start, impression='2')
        client = APIClient()
        client.force_authenticate(self.other)
        client.post(URL, {'session': str(other_session.pk), 'logs': [], 'remove_keys': ['a']}, format='json')
        self.assertEqual(WorkoutLog.objects.filter(pk=mine.data['logs'][0]['id']).count(), 1)
        self.assertEqual(self.client.post(URL, {'session': str(self.session.pk), 'logs': [], 'remove_keys': 'a'}, format='json').status_code, 400)

    def test_one_invalid_set_rolls_back_the_whole_batch_and_leaves_the_session_open(self):
        response = self.finish([self.set_row('a'), self.set_row('b', minutes=10, repetitions='not a number')])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 0)
        self.assertEqual(FinishedRow.objects.count(), 0)
        self.session.refresh_from_db()
        self.assertIsNone(self.session.datetime_end)

    def test_a_session_left_open_past_the_maximum_closes_at_its_last_set_instead_of_being_refused(self):
        self.session.datetime_start = timezone.now() - datetime.timedelta(hours=8)
        self.session.save()
        self.start = self.session.datetime_start
        response = self.finish([self.set_row('a', minutes=30), self.set_row('b', minutes=75)], datetime_end=timezone.now().isoformat())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.data['end_adjusted'])
        self.session.refresh_from_db()
        self.assertEqual(self.session.datetime_end, self.start + datetime.timedelta(minutes=75))
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 2)

    def test_the_end_never_passes_the_maximum_even_when_the_last_set_does(self):
        self.session.datetime_start = timezone.now() - datetime.timedelta(hours=9)
        self.session.save()
        self.start = self.session.datetime_start
        response = self.finish([self.set_row('a', minutes=30), self.set_row('b', minutes=7 * 60)], datetime_end=timezone.now().isoformat())
        self.assertEqual(response.status_code, 200, response.content)
        self.session.refresh_from_db()
        self.assertEqual(self.session.datetime_end - self.start, self.session.max_duration())

    def test_a_session_opened_and_left_idle_starts_at_its_first_set(self):
        self.session.datetime_start = timezone.now() - datetime.timedelta(hours=30)
        self.session.save()
        self.start = self.session.datetime_start
        first = self.start + datetime.timedelta(hours=28)
        rows = [self.set_row('a', minutes=28 * 60), self.set_row('b', minutes=28 * 60 + 40)]
        response = self.finish(rows, datetime_end=(first + datetime.timedelta(minutes=50)).isoformat())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.data['end_adjusted'])
        self.session.refresh_from_db()
        self.assertEqual(self.session.datetime_start, first)
        self.assertEqual(self.session.datetime_end, first + datetime.timedelta(minutes=50))

    def test_a_workout_that_crosses_midnight_keeps_its_start(self):
        self.session.datetime_start = datetime.datetime(2026, 10, 19, 21, 0, tzinfo=datetime.timezone.utc)
        self.session.save()
        self.start = self.session.datetime_start
        rows = [self.set_row('a', minutes=5), self.set_row('b', minutes=110)]
        response = self.finish(rows, datetime_end=(self.start + datetime.timedelta(minutes=120)).isoformat())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.data['end_adjusted'])
        self.session.refresh_from_db()
        self.assertEqual(self.session.datetime_start, self.start)
        self.assertEqual(self.session.datetime_end, self.start + datetime.timedelta(minutes=120))

    def test_a_normal_end_is_left_alone(self):
        response = self.finish([self.set_row('a')])
        self.assertFalse(response.data['end_adjusted'])
        self.session.refresh_from_db()
        self.assertEqual(self.session.datetime_end, self.start + datetime.timedelta(minutes=40))

    def test_end_false_writes_the_sets_but_keeps_the_session_open(self):
        response = self.finish([self.set_row('a')], end=False)
        self.assertEqual(response.status_code, 200)
        self.session.refresh_from_db()
        self.assertIsNone(self.session.datetime_end)
        self.assertEqual(WorkoutLog.objects.filter(session=self.session).count(), 1)

    def test_someone_elses_session_or_routine_is_refused_and_nothing_is_written(self):
        theirs = WorkoutSession.objects.create(user=self.other, datetime_start=self.start, impression='2')
        refused = self.client.post(URL, {'session': str(theirs.pk), 'logs': [self.set_row('a')], 'end': False}, format='json')
        self.assertEqual(refused.status_code, 404)
        routine = Routine.objects.create(user=self.other, name='theirs', start=datetime.date.today(), end=datetime.date.today())
        response = self.finish([self.set_row('a'), self.set_row('b', routine=routine.pk)])
        self.assertEqual(response.status_code, 403)
        self.assertEqual(WorkoutLog.objects.count(), 0)

    def test_rejects_missing_or_duplicate_row_keys(self):
        self.assertEqual(self.finish([{'exercise': self.exercise.pk}]).status_code, 400)
        self.assertEqual(self.finish([self.set_row('a'), self.set_row('a')]).status_code, 400)
