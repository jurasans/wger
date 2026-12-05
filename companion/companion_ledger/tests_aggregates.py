# -*- coding: utf-8 -*-

# S-125 - the recovery inputs endpoint: one row per set with the exercise's muscles and the slot entry's type.
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from wger.core.models import License, WeightUnit
from wger.exercises.models import Exercise, ExerciseCategory, Muscle
from wger.manager.models import Day, Routine, Slot, SlotEntry, WorkoutLog, WorkoutSession

from .tests_earnings import _reference_data

URL = '/api/v2/companion/aggregates/recovery-inputs/'


class RecoveryInputsTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        category = ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms')
        self.chest = Muscle.objects.create(name='Pectoralis', name_en='Chest', is_front=True)
        self.triceps = Muscle.objects.create(name='Triceps', name_en='Triceps', is_front=False)
        self.press = Exercise.objects.create(category=category, license=license, license_author='t')
        self.press.muscles.add(self.chest)
        self.press.muscles_secondary.add(self.triceps)
        routine = Routine.objects.create(user=self.user, name='R', start='2026-01-01', end='2026-02-01')
        day = Day.objects.create(routine=routine, order=1, name='Push', description='', is_rest=False)
        slot = Slot.objects.create(day=day, order=1, comment='')
        self.entry = SlotEntry.objects.create(slot=slot, order=1, exercise=self.press, type='dropset')
        self.now = timezone.now()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def log(self, user, when, entry=None, rir=None):
        session = WorkoutSession.objects.create(user=user, datetime_start=when, impression='2')
        return WorkoutLog.objects.create(
            user=user, session=session, exercise=self.press, slot_entry=entry, repetitions=8, weight=20,
            weight_unit_id=1, repetitions_unit_id=1, date=when, rir=rir,
        )

    def get(self, since):
        return self.client.get(URL, {'since': since.isoformat()})

    def test_returns_each_set_with_its_muscles_and_entry_type_oldest_first(self):
        older = self.log(self.user, self.now - datetime.timedelta(days=2), entry=self.entry, rir=2)
        newer = self.log(self.user, self.now - datetime.timedelta(days=1))
        rows = self.get(self.now - datetime.timedelta(days=7)).data
        self.assertEqual([r['exercise'] for r in rows], [self.press.pk, self.press.pk])
        self.assertEqual(rows[0]['slot_entry_type'], 'dropset')
        self.assertEqual(rows[0]['muscles'], [self.chest.pk])
        self.assertEqual(rows[0]['muscles_secondary'], [self.triceps.pk])
        self.assertIsNotNone(rows[0]['rir'])
        self.assertEqual((Decimal(rows[0]['repetitions']), rows[0]['weight_unit']), (Decimal('8'), 1))
        self.assertEqual(Decimal(rows[0]['weight']), Decimal('20'))
        self.assertEqual(rows[0]['session'], str(older.session_id))
        self.assertIsNone(rows[1]['slot_entry_type'])
        self.assertIsNone(rows[1]['rir'])
        self.assertLess(rows[0]['date'], rows[1]['date'])
        self.assertTrue(older.pk and newer.pk)

    def test_only_the_window_and_only_the_callers_own_sets(self):
        self.log(self.user, self.now - datetime.timedelta(days=30))
        self.log(self.other, self.now - datetime.timedelta(days=1))
        mine = self.log(self.user, self.now - datetime.timedelta(days=1))
        rows = self.get(self.now - datetime.timedelta(days=7)).data
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['date'], mine.date.isoformat())

    def test_a_missing_or_bad_since_is_a_400_and_anonymous_is_refused(self):
        self.assertEqual(self.client.get(URL).status_code, 400)
        self.assertEqual(self.client.get(URL, {'since': 'yesterday'}).status_code, 400)
        self.assertEqual(APIClient().get(URL, {'since': self.now.isoformat()}).status_code, 403)


LOGS_URL = '/api/v2/companion/aggregates/logs/'


class LogRowsTestCase(RecoveryInputsTestCase):
    def setUp(self):
        super().setUp()
        license = License.objects.first()
        self.legs_category = ExerciseCategory.objects.create(name='Legs')
        self.squat = Exercise.objects.create(category=self.legs_category, license=license, license_author='t')

    def rows(self, **params):
        response = self.client.get(LOGS_URL, params)
        self.assertEqual(response.status_code, 200)
        return response.data

    def log_squat(self, when):
        session = WorkoutSession.objects.create(user=self.user, datetime_start=when, impression='2')
        return WorkoutLog.objects.create(
            user=self.user, session=session, exercise=self.squat, repetitions=5, weight=100,
            weight_unit_id=1, repetitions_unit_id=1, date=when,
        )

    def test_rows_look_like_workout_logs_with_the_exercise_category(self):
        self.log(self.user, self.now - datetime.timedelta(days=1), entry=self.entry, rir=2)
        row = self.rows()[0]
        self.assertEqual(
            sorted(row), sorted(['id', 'date', 'session', 'exercise', 'routine', 'slot_entry', 'repetitions_unit', 'repetitions', 'weight_unit', 'weight', 'rir', 'category'])
        )
        self.assertEqual((row['exercise'], row['slot_entry'], row['category']), (self.press.pk, self.entry.pk, self.press.category.name))
        self.assertEqual((row['repetitions_unit'], row['weight_unit'], Decimal(row['weight'])), (1, 1, Decimal('20')))

    def test_a_category_limits_the_rows_across_every_exercise_in_it(self):
        self.log(self.user, self.now - datetime.timedelta(days=3))
        self.log_squat(self.now - datetime.timedelta(days=2))
        self.log_squat(self.now - datetime.timedelta(days=1))
        legs = self.rows(category='Legs')
        self.assertEqual([r['exercise'] for r in legs], [self.squat.pk, self.squat.pk])
        self.assertEqual({r['category'] for r in legs}, {'Legs'})
        self.assertEqual(len(self.rows()), 3)

    def test_oldest_first_and_latest_returns_the_newest_n_oldest_first(self):
        for days in (5, 4, 3, 2, 1):
            self.log_squat(self.now - datetime.timedelta(days=days))
        everything = self.rows()
        self.assertEqual([r['date'] for r in everything], sorted(r['date'] for r in everything))
        latest = self.rows(latest=2)
        self.assertEqual([r['date'] for r in latest], [r['date'] for r in everything[-2:]])

    def test_since_and_validation(self):
        old = self.log_squat(self.now - datetime.timedelta(days=30))
        self.log_squat(self.now - datetime.timedelta(days=1))
        self.assertEqual(len(self.rows(since=(self.now - datetime.timedelta(days=7)).isoformat())), 1)
        self.assertEqual(self.client.get(LOGS_URL, {'since': 'nonsense'}).status_code, 400)
        self.assertEqual(self.client.get(LOGS_URL, {'latest': 'many'}).status_code, 400)
        self.assertEqual(old.exercise_id, self.squat.pk)

    def test_only_your_own_sets_and_signed_in_users_only(self):
        self.log(self.other, self.now - datetime.timedelta(days=1))
        self.assertEqual(self.rows(), [])
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(LOGS_URL).status_code, 403)


class ExerciseFilterTestCase(LogRowsTestCase):
    def test_exercise_filter_limits_to_those_exercises(self):
        self.log(self.user, self.now - datetime.timedelta(days=3))
        self.log_squat(self.now - datetime.timedelta(days=2))
        self.assertEqual({r['exercise'] for r in self.rows(exercise=str(self.squat.pk))}, {self.squat.pk})
        self.assertEqual(len(self.rows(exercise=f'{self.squat.pk},{self.press.pk}')), 2)
        self.assertEqual(self.client.get(LOGS_URL, {'exercise': 'x'}).status_code, 400)


PRS_URL = '/api/v2/companion/aggregates/latest-prs/'


class LatestPrsTestCase(LogRowsTestCase):
    def setUp(self):
        super().setUp()
        WeightUnit.objects.get_or_create(pk=8, defaults={'name': 'Band assistance'})

    def put(self, exercise, day, reps, weight, unit=1, user=None):
        when = datetime.datetime(2026, 1, 1, 10, tzinfo=datetime.timezone.utc) + datetime.timedelta(days=day)
        session = WorkoutSession.objects.create(user=user or self.user, datetime_start=when, impression='2')
        return WorkoutLog.objects.create(
            user=user or self.user, session=session, exercise=exercise, repetitions=reps, weight=weight,
            weight_unit_id=unit if weight is not None else None, repetitions_unit_id=1, date=when,
        )

    def prs(self, *exercises):
        response = self.client.get(PRS_URL, {'exercise': ','.join(str(e.pk) for e in exercises)})
        self.assertEqual(response.status_code, 200)
        return {row['exercise']: row for row in response.data}

    def test_is_empty_for_an_exercise_logged_on_one_day(self):
        self.put(self.press, 0, 5, 50)
        self.put(self.press, 0, 6, 60)
        self.assertEqual(self.prs(self.press), {})

    def test_returns_the_newest_day_that_beat_all_earlier_days_with_that_days_best_set(self):
        for day, reps, weight in [(0, 5, 50), (7, 5, 60), (14, 4, 55), (21, 5, 70), (21, 3, 80)]:
            self.put(self.press, day, reps, weight)
        pr = self.prs(self.press)[self.press.pk]
        self.assertEqual((pr['reps'], pr['weight'], pr['date'][:10]), (3, 80, '2026-01-22'))

    def test_a_later_day_that_only_matches_the_best_is_not_a_pr(self):
        for day, reps, weight in [(0, 5, 50), (7, 5, 60), (14, 5, 60)]:
            self.put(self.press, day, reps, weight)
        self.assertEqual(self.prs(self.press)[self.press.pk]['date'][:10], '2026-01-08')

    def test_bodyweight_reps_pr_and_band_assistance_where_less_is_the_win(self):
        self.put(self.press, 0, 10, None)
        self.put(self.press, 7, 12, None)
        self.put(self.squat, 0, 8, 30, unit=8)
        self.put(self.squat, 7, 8, 20, unit=8)
        prs = self.prs(self.press, self.squat)
        self.assertEqual((prs[self.press.pk]['reps'], prs[self.press.pk]['weight']), (12, 0))
        self.assertEqual(prs[self.squat.pk]['weight'], 20)

    def test_only_your_own_sets_and_ids_are_required(self):
        self.put(self.press, 0, 5, 50, user=self.other)
        self.put(self.press, 7, 5, 60, user=self.other)
        self.assertEqual(self.prs(self.press), {})
        self.assertEqual(self.client.get(PRS_URL).status_code, 400)


SUMMARIES_URL = '/api/v2/companion/aggregates/session-summaries/'


class SessionSummariesTestCase(LatestPrsTestCase):
    def test_counts_sets_sums_volume_and_lists_categories_per_session(self):
        a = self.put(self.press, 0, 8, 20)
        b = self.put(self.squat, 1, 10, None)
        a2 = WorkoutLog.objects.create(
            user=self.user, session=a.session, exercise=self.squat, repetitions=5, weight=100,
            weight_unit_id=1, repetitions_unit_id=1, date=a.date,
        )
        ids = f'{a.session_id},{b.session_id}'
        rows = {r['session']: r for r in self.client.get(SUMMARIES_URL, {'session': ids}).data}
        self.assertEqual(rows[str(a.session_id)]['sets'], 2)
        self.assertEqual(rows[str(a.session_id)]['volume'], 8 * 20 + 5 * 100)
        self.assertEqual(rows[str(a.session_id)]['categories'], sorted([self.press.category.name, 'Legs']))
        self.assertEqual((rows[str(b.session_id)]['sets'], rows[str(b.session_id)]['volume']), (1, 0))
        self.assertTrue(a2.pk)

    def test_an_empty_session_is_zeros_others_sessions_are_not_counted_and_input_is_validated(self):
        empty = WorkoutSession.objects.create(user=self.user, datetime_start=self.now, impression='2')
        theirs = self.put(self.press, 0, 5, 50, user=self.other)
        rows = self.client.get(SUMMARIES_URL, {'session': f'{empty.pk},{theirs.session_id}'}).data
        self.assertEqual([(r['sets'], r['volume'], r['categories']) for r in rows], [(0, 0, []), (0, 0, [])])
        self.assertEqual(self.client.get(SUMMARIES_URL).status_code, 400)
        self.assertEqual(self.client.get(SUMMARIES_URL, {'session': 'nope'}).status_code, 400)


class RoutineExercisesTestCase(RecoveryInputsTestCase):
    def add(self, user, is_template=False):
        exercise = Exercise.objects.create(category=self.press.category, license=self.press.license, license_author='t')
        routine = Routine.objects.create(user=user, name='T', start='2026-01-01', end='2026-02-01', is_template=is_template)
        day = Day.objects.create(routine=routine, order=1, name='D', description='', is_rest=False)
        slot = Slot.objects.create(day=day, order=1, comment='')
        SlotEntry.objects.create(slot=slot, order=1, exercise=exercise)
        SlotEntry.objects.create(slot=slot, order=2, exercise=self.press)
        return exercise

    def test_lists_each_exercise_of_the_callers_own_non_template_routines_once(self):
        mine = self.add(self.user)
        template = self.add(self.user, is_template=True)
        theirs = self.add(self.other)
        ids = self.client.get('/api/v2/companion/aggregates/routine-exercises/').data
        self.assertEqual(sorted(ids), sorted([self.press.pk, mine.pk]))
        self.assertNotIn(template.pk, ids)
        self.assertNotIn(theirs.pk, ids)

    def test_needs_a_login(self):
        self.assertEqual(APIClient().get('/api/v2/companion/aggregates/routine-exercises/').status_code, 403)
