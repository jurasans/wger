# -*- coding: utf-8 -*-

# wger-companion S-11 - the companion trophy checkers, their seed rows and the instance-admin API.
import datetime
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from wger.companion_ledger.models import LedgerEntry
from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.gallery.models import Image as GalleryImage
from wger.manager.models import WorkoutLog, WorkoutSession
from wger.trophies.checkers.registry import CheckerRegistry
from wger.trophies.models import Trophy, UserTrophy

from .checkers import COMPANION_CHECKERS, PR_TROPHY_NAME

KG, LB = 1, 2


def reference_data():
    call_command('loaddata', 'languages', 'licenses', 'setting_repetition_units', 'setting_weight_units', verbosity=0)


def checker(key, user, **params):
    trophy = Trophy(name='t', checker_class=key, checker_params=params)
    return CheckerRegistry.get_checker_class(key)(user, trophy, params)


class CheckerTestCase(APITestCase):
    def setUp(self):
        reference_data()
        self.user = User.objects.create_user('lifter', password='x')
        self.license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        self.exercise = Exercise.objects.create(
            category=ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms'),
            license=self.license,
            license_author='t',
        )

    def session(self):
        return WorkoutSession.objects.create(
            user=self.user, datetime_start=timezone.now(), datetime_end=timezone.now(), impression='2'
        )

    def log(self, session, reps, weight, unit=KG):
        return WorkoutLog.objects.create(
            user=self.user,
            session=session,
            exercise=self.exercise,
            repetitions=reps,
            weight=Decimal(weight),
            weight_unit_id=unit,
            repetitions_unit_id=1,
        )


class RegistrationTestCase(CheckerTestCase):
    def test_every_companion_checker_is_registered_with_wger(self):
        for key, cls in COMPANION_CHECKERS.items():
            self.assertIs(CheckerRegistry.get_checker_class(key), cls)

    def test_seed_rows_exist_and_use_known_checkers(self):
        names = {'First Record', 'Heavy Session', 'Full Gallery', 'Big Spender', 'Quarter Thousand'}
        rows = Trophy.objects.filter(name__in=names)
        self.assertEqual(rows.count(), len(names))
        for trophy in Trophy.objects.filter(order__gte=1000):
            self.assertIsNotNone(CheckerRegistry.get_checker_class(trophy.checker_class), trophy.name)
            self.assertTrue(checker(trophy.checker_class, self.user, **trophy.checker_params).validate_params(), trophy.name)


class SessionVolumeTestCase(CheckerTestCase):
    def test_uses_the_heaviest_single_session_not_the_lifetime_total(self):
        first, second = self.session(), self.session()
        self.log(first, 10, '60')
        self.log(first, 10, '60')
        self.log(second, 10, '50')
        c = checker('companion_session_volume', self.user, kg=1000)
        self.assertEqual(c.get_current_value(), 1200)
        self.assertTrue(c.check())
        self.assertFalse(checker('companion_session_volume', self.user, kg=1500).check())

    def test_pounds_convert_and_other_units_are_ignored(self):
        session = self.session()
        self.log(session, 10, '100', LB)
        self.log(session, 10, '50', 3)
        self.assertAlmostEqual(checker('companion_session_volume', self.user, kg=1).get_current_value(), 453.59, places=1)

    def test_progress_is_capped_and_shown(self):
        self.log(self.session(), 10, '50')
        c = checker('companion_session_volume', self.user, kg=1000)
        self.assertEqual(c.get_progress(), 50.0)
        self.assertEqual(c.get_progress_display(), '500 / 1,000 kg')

    def test_invalid_params_never_award(self):
        self.log(self.session(), 10, '50')
        self.assertFalse(checker('companion_session_volume', self.user, kg='x').check())
        self.assertFalse(checker('companion_session_volume', self.user).check())
        self.assertFalse(checker('companion_session_volume', self.user, kg=True).validate_params())


class PrTestCase(CheckerTestCase):
    def pr(self, exercise_id=None):
        trophy = Trophy.objects.get(name=PR_TROPHY_NAME)
        return UserTrophy.objects.create(
            user=self.user, trophy=trophy, progress=100, context_data={'exercise_id': exercise_id or self.exercise.id}
        )

    def test_counts_wgers_personal_record_awards(self):
        c = checker('companion_pr_count', self.user, count=2)
        self.assertFalse(c.check())
        self.pr()
        self.pr()
        self.assertTrue(c.check())
        self.assertEqual(c.get_progress_display(), '2 / 2 PRs')

    def test_routine_all_pr_needs_every_exercise_of_the_current_routine(self):
        from wger.manager.models import Day, Routine, Slot, SlotEntry

        today = timezone.localdate()
        routine = Routine.objects.create(
            user=self.user, name='r', start=today - datetime.timedelta(days=1), end=today + datetime.timedelta(days=30)
        )
        slot = Slot.objects.create(day=Day.objects.create(routine=routine, name='d'), order=1)
        other = Exercise.objects.create(category=self.exercise.category, license=self.license, license_author='t')
        for exercise in (self.exercise, other):
            SlotEntry.objects.create(slot=slot, exercise=exercise, order=1, repetition_unit_id=1, weight_unit_id=KG)

        c = checker('companion_routine_all_pr', self.user)
        self.assertFalse(c.check())
        self.pr(self.exercise.id)
        self.assertFalse(c.check())
        self.assertEqual(c.get_progress(), 50.0)
        self.pr(other.id)
        self.assertTrue(c.check())

    def test_routine_all_pr_without_a_current_routine_is_never_earned(self):
        self.assertFalse(checker('companion_routine_all_pr', self.user).check())


class PhotoAndLedgerTestCase(CheckerTestCase):
    def photo(self, date, slot):
        GalleryImage.objects.bulk_create(
            [GalleryImage(user=self.user, date=date, description=f'progress:{slot}', image='x.jpg', width=1, height=1)]
        )

    def test_photo_slots_counts_distinct_slots_on_the_best_single_date(self):
        day = datetime.date(2026, 1, 5)
        for slot in ('front-posed', 'front-relaxed', 'left'):
            self.photo(day, slot)
        self.photo(day, 'left')
        self.photo(datetime.date(2026, 1, 6), 'right')
        GalleryImage.objects.bulk_create(
            [GalleryImage(user=self.user, date=day, description='holiday', image='y.jpg', width=1, height=1)]
        )
        c = checker('companion_photo_slots', self.user, slots=6)
        self.assertEqual(c.get_current_value(), 3)
        self.assertFalse(c.check())
        for slot in ('back-posed', 'back-relaxed', 'right'):
            self.photo(day, slot)
        self.assertTrue(c.check())

    def test_ledger_checkers_ignore_free_markers_and_consumes(self):
        def entry(kind, cost, key='x'):
            LedgerEntry.objects.create(id=uuid.uuid4(), user=self.user, kind=kind, item_key=key, cost_copper=cost)

        entry('purchase', 0, 'ticket_def:a')
        entry('consume', 0, 'ticket:a')
        self.assertFalse(checker('companion_ledger_purchases', self.user, count=1).check())
        entry('purchase', 6000)
        entry('purchase', 5000)
        self.assertTrue(checker('companion_ledger_purchases', self.user, count=2).check())
        self.assertEqual(checker('companion_ledger_spend', self.user, copper=11000).get_current_value(), 11000)
        self.assertTrue(checker('companion_ledger_spend', self.user, copper=11000).check())
        self.assertFalse(checker('companion_ledger_spend', self.user, copper=11001).check())


class AdminApiTestCase(APITestCase):
    def setUp(self):
        reference_data()
        self.admin = User.objects.create_user('admin', password='x', is_staff=True)
        self.member = User.objects.create_user('member', password='x')

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def create_payload(self, **overrides):
        return {
            'name': 'Sixty Sessions',
            'description': 'Complete 60 workouts.',
            'trophy_type': 'count',
            'checker_class': 'workout_count_based',
            'checker_params': {'count': 60},
            **overrides,
        }

    def test_role_probe(self):
        self.assertTrue(self.as_user(self.admin).get('/api/v2/instance/role/').json()['is_admin'])
        self.assertFalse(self.as_user(self.member).get('/api/v2/instance/role/').json()['is_admin'])
        superuser = User.objects.create_user('root', password='x', is_superuser=True)
        self.assertTrue(self.as_user(superuser).get('/api/v2/instance/role/').json()['is_admin'])

    def test_every_endpoint_is_admin_only(self):
        client = self.as_user(self.member)
        self.assertEqual(client.get('/api/v2/trophy-admin/trophies/').status_code, 403)
        self.assertEqual(client.post('/api/v2/trophy-admin/trophies/', self.create_payload(), format='json').status_code, 403)
        self.assertEqual(client.get('/api/v2/trophy-admin/checkers/').status_code, 403)
        trophy = Trophy.objects.first()
        self.assertEqual(client.patch(f'/api/v2/trophy-admin/trophies/{trophy.id}/', {'is_active': False}, format='json').status_code, 403)

    def test_list_includes_inactive_and_hidden_trophies(self):
        Trophy.objects.filter(name='Heavy Session').update(is_active=False)
        names = {row['name'] for row in self.as_user(self.admin).get('/api/v2/trophy-admin/trophies/').json()}
        self.assertIn('Heavy Session', names)
        self.assertIn('Personal Record', names)

    def test_create_validates_the_checker_and_its_params(self):
        client = self.as_user(self.admin)
        bad_class = client.post('/api/v2/trophy-admin/trophies/', self.create_payload(checker_class='nope'), format='json')
        self.assertEqual(bad_class.status_code, 400)
        bad_params = client.post('/api/v2/trophy-admin/trophies/', self.create_payload(checker_params={'count': -1}), format='json')
        self.assertEqual(bad_params.status_code, 400)
        ok = client.post('/api/v2/trophy-admin/trophies/', self.create_payload(), format='json')
        self.assertEqual(ok.status_code, 201)
        self.assertTrue(Trophy.objects.filter(name='Sixty Sessions', checker_params={'count': 60}).exists())

    def test_new_trophy_is_awarded_to_users_who_already_qualify(self):
        for _ in range(3):
            WorkoutSession.objects.create(user=self.member, datetime_start=timezone.now(), impression='2')
        User.objects.filter(pk=self.member.pk).update(last_login=timezone.now())
        self.as_user(self.admin).post(
            '/api/v2/trophy-admin/trophies/', self.create_payload(name='Three', checker_params={'count': 3}), format='json'
        )
        self.assertTrue(UserTrophy.objects.filter(user=self.member, trophy__name='Three').exists())

    def test_patch_edits_and_deactivates_without_touching_earned_trophies(self):
        trophy = Trophy.objects.get(name='First Purchase')
        UserTrophy.objects.create(user=self.member, trophy=trophy, progress=100)
        client = self.as_user(self.admin)
        response = client.patch(
            f'/api/v2/trophy-admin/trophies/{trophy.id}/',
            {'name': 'Shopper', 'checker_params': {'count': 2}, 'is_active': False},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        trophy.refresh_from_db()
        self.assertEqual((trophy.name, trophy.checker_params, trophy.is_active), ('Shopper', {'count': 2}, False))
        self.assertTrue(UserTrophy.objects.filter(user=self.member, trophy=trophy).exists())
        bad = client.patch(f'/api/v2/trophy-admin/trophies/{trophy.id}/', {'checker_params': {'count': 'x'}}, format='json')
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(client.patch('/api/v2/trophy-admin/trophies/999999/', {'name': 'x'}, format='json').status_code, 404)

    def test_checker_catalog_lists_native_and_companion_checkers_with_param_shapes(self):
        rows = {row['key']: row['params'] for row in self.as_user(self.admin).get('/api/v2/trophy-admin/checkers/').json()}
        self.assertEqual(rows['streak'], {'days': 'int'})
        self.assertEqual(rows['companion_session_volume'], {'kg': 'number'})
        self.assertNotIn('personal_record', rows)
