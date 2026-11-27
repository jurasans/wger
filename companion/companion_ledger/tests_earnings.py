# -*- coding: utf-8 -*-

# S-100 - server-side earnings and purchase validation. The pure-rule tests mirror the SPA's own fixtures
# (src/gamification/*.test.ts) so the two implementations stay in step.
import datetime
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from wger.companion_gym.models import GymEconomyOverride
from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.gym.models import Gym
from wger.manager.models import WorkoutLog, WorkoutSession

from . import earn
from .accrual import accrue_session, lifetime_copper, rebuild_user
from .economy import DEFAULTS, effective_economy
from .models import EarnedSession, LedgerEntry

ECONOMY = DEFAULTS
EARN = ECONOMY['earn']
SHOP = ECONOMY['shop']
KG = 1


class EarnRulesTest(SimpleTestCase):
    def test_price_session_matches_the_spa_fixtures(self):
        full = earn.price_session(ECONOMY, set_count=20, pr_count=1, adherent=True, streak_length=3, minutes=0)
        self.assertEqual(
            full['total'],
            EARN['session_complete'] + 20 * EARN['per_logged_set'] + EARN['per_pr'] + EARN['full_adherence'] + 3 * EARN['streak_bonus_per_length'],
        )
        self.assertEqual(len(full['lines']), 5)
        small = earn.price_session(ECONOMY, set_count=5, pr_count=0, adherent=False, streak_length=1, minutes=0)
        self.assertEqual(small['total'], EARN['session_complete'] + 5 * EARN['per_logged_set'] + EARN['streak_bonus_per_length'])
        self.assertEqual([line['key'] for line in small['lines']], ['session_complete', 'per_logged_set', 'streak_bonus'])
        capped = earn.price_session(ECONOMY, set_count=0, pr_count=0, adherent=False, streak_length=1000, minutes=0)
        self.assertEqual(next(line['copper'] for line in capped['lines'] if line['key'] == 'streak_bonus'), EARN['streak_bonus_cap'])
        timed = earn.price_session(ECONOMY, set_count=0, pr_count=0, adherent=False, streak_length=0, minutes=45)
        self.assertEqual(next(line['copper'] for line in timed['lines'] if line['key'] == 'per_minute'), 45 * EARN['per_minute'])

    def test_worked_example_thirty_minutes_twenty_sets_one_pr_adherent_streak_five(self):
        priced = earn.price_session(ECONOMY, set_count=20, pr_count=1, adherent=True, streak_length=5, minutes=30)
        self.assertEqual(EARN['per_minute'] * 30, 20010)
        self.assertEqual(priced['total'], 2500 + 20 * 100 + 500 + 2500 + 1500 + 20010)

    def test_streak_lengths_follow_the_grace_window(self):
        d = '2026-06-01'

        def plus(days):
            return (datetime.date.fromisoformat(d) + datetime.timedelta(days=days)).isoformat()

        grace = ECONOMY['streak']['grace_rest_days']
        self.assertEqual(earn.streak_lengths([d, plus(1), plus(3)], grace), [1, 2, 3])
        self.assertEqual(earn.streak_lengths([d, plus(grace + 1)], grace), [1, 2])
        self.assertEqual(earn.streak_lengths([d, plus(grace + 2)], grace), [1, 1])
        self.assertEqual(earn.streak_lengths([d, d], grace), [1])

    def test_pr_rules(self):
        before = '2026-05-01T10:00:00+00:00'
        today = '2026-06-01'
        history = {1: [(before, 10, '20', KG)]}
        self.assertEqual(earn.pr_exercise_ids([(1, 11, '20', KG, today)], history), [1])
        self.assertEqual(earn.pr_exercise_ids([(1, 10, '20', KG, today)], history), [])
        self.assertEqual(earn.pr_exercise_ids([(1, 11, '20', KG, today), (1, 12, '20', KG, today)], history), [1])
        self.assertEqual(earn.pr_exercise_ids([(1, 99, '99', KG, today)], {}), [])
        assist = {1: [(before, 10, '20', earn.ASSISTANCE_WEIGHT_UNIT)]}
        self.assertEqual(earn.pr_exercise_ids([(1, 10, '15', earn.ASSISTANCE_WEIGHT_UNIT, today)], assist), [1])

    def test_records_mirror_the_spa(self):
        before, earlier, today = '2026-05-01', '2026-04-01', '2026-06-01'
        records = earn.exercise_records

        def s(reps, weight, unit=KG):
            return (today, reps, weight, unit)

        def h(reps, weight, day=before, unit=KG):
            return (day, reps, weight, unit)

        self.assertEqual(records([s(2, 100)], [h(8, 80)])[0], 'weight')
        self.assertEqual(records([s(5, 100)], [h(3, 100), h(30, 20)]), ['repsAtWeight'])
        self.assertEqual(records([s(7, 80)], [h(8, 100), h(12, 60)]), [])
        self.assertEqual(records([s(13, 60)], [h(8, 100), h(12, 60)]), ['repsAtWeight', 'reps'])
        self.assertEqual(records([s(9, 0, None)], [h(8, None, unit=None)]), ['reps'])
        self.assertEqual(records([s(6, 90)], [h(5, 100), h(8, 60)]), ['repsAtWeight', 'volume'])
        self.assertEqual(records([s(5, 100)], [h(5, 100)]), [])
        self.assertEqual(records([s(5, 100)], []), [])
        self.assertEqual(records([s(5, 200, 2)], [h(5, 100)]), [])
        self.assertEqual(records([s(5, 225, 2)], [h(5, 100)])[0], 'weight')
        self.assertEqual(records([s(10, 6, 7)], [h(10, 5, unit=7)])[0], 'weight')
        total = [s(5, 80)] * 4
        self.assertEqual(records(total, [h(5, 100)] * 3), ['sessionVolume'])
        assist = [h(5, 20, unit=8), h(5, 40, unit=8)]
        self.assertEqual(records([s(10, 25, 8)], assist), ['repsAtWeight', 'reps', 'assistLoad'])
        self.assertEqual(records([s(5, 15, 8)], assist), ['weight', 'repsAtWeight', 'assistLoad'])
        self.assertEqual(records([s(10, 30, 8)], assist), ['repsAtWeight', 'reps'])
        self.assertNotIn('assistLoad', records([s(2, 25, 8)], assist))
        self.assertEqual(records([s(9, 90)], [h(30, 90, earlier)]), [])

    def test_active_minutes_cap_idle_gaps(self):
        start = datetime.datetime(2026, 6, 1, 10, 0, tzinfo=datetime.timezone.utc)
        end = start + datetime.timedelta(minutes=60)
        sets = [start + datetime.timedelta(minutes=5), start + datetime.timedelta(minutes=55)]
        # 5 + (50 capped to 10) + 5 = 20
        self.assertEqual(earn.active_minutes(start, end, sets, 10), 20)

    def test_adherence(self):
        self.assertFalse(earn.is_fully_adherent({}, None))
        self.assertTrue(earn.is_fully_adherent({1: 3, 2: 1}, {1: 3, 2: 1}))
        self.assertFalse(earn.is_fully_adherent({1: 2}, {1: 3}))


def _reference_data():
    call_command('loaddata', 'languages', 'licenses', 'setting_repetition_units', 'setting_weight_units', verbosity=0)


class LedgerEarningsTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.gym = Gym.objects.create(name='Home gym')
        self.user = User.objects.create_user('lifter', password='x')
        self.user.userprofile.gym = self.gym
        self.user.userprofile.save()
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        self.exercise = Exercise.objects.create(
            category=ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms'),
            license=license,
            license_author='t',
        )
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        GymEconomyOverride.objects.create(gym=self.gym, section='policy', key='coins_spendable', value='true')

    def end_session(self, days_ago=0, sets=2, reps=10, weight='20'):
        start = timezone.now() - datetime.timedelta(days=days_ago, hours=1)
        # TestCase wraps each test in a transaction, so the on_commit accrual only runs when captured explicitly.
        with self.captureOnCommitCallbacks(execute=True):
            session = WorkoutSession.objects.create(
                user=self.user, datetime_start=start, datetime_end=start + datetime.timedelta(minutes=30), impression='2'
            )
            for i in range(sets):
                WorkoutLog.objects.create(
                    user=self.user,
                    session=session,
                    exercise=self.exercise,
                    repetitions=reps,
                    weight=Decimal(weight),
                    weight_unit_id=KG,
                    repetitions_unit_id=1,
                    date=start + datetime.timedelta(minutes=5 * (i + 1)),
                )
        return session

    def earn_coins(self, copper_target):
        """Ends sessions on separate days until the user has earned at least copper_target."""
        for days in range(400):
            if lifetime_copper(self.user) >= copper_target:
                return
            self.end_session(days_ago=days, sets=10)
        self.fail('could not earn enough coins')

    def buy(self, item_key, cost, meta=None, entry_id=None, **extra):
        return self.client.post(
            '/api/v2/ledger/purchase/',
            {'id': str(entry_id or uuid.uuid4()), 'item_key': item_key, 'cost_copper': cost, 'meta': meta, **extra},
            format='json',
        )

    def test_a_session_end_accrues_coins_with_itemized_lines(self):
        session = self.end_session(sets=3)
        earned = EarnedSession.objects.get(session=session)
        keys = [line['key'] for line in earned.lines]
        self.assertIn('session_complete', keys)
        self.assertIn('per_logged_set', keys)
        self.assertEqual(earned.copper, sum(line['copper'] for line in earned.lines))
        self.assertEqual(lifetime_copper(self.user), earned.copper)

    def test_an_open_session_or_one_without_logs_earns_nothing_and_deleting_removes_the_coins(self):
        with self.captureOnCommitCallbacks(execute=True):
            WorkoutSession.objects.create(user=self.user, datetime_start=timezone.now(), impression='2')
            ended = WorkoutSession.objects.create(
                user=self.user, datetime_start=timezone.now() - datetime.timedelta(hours=2), datetime_end=timezone.now(), impression='2'
            )
        self.assertEqual(lifetime_copper(self.user), 0)
        self.assertFalse(EarnedSession.objects.filter(session=ended).exists())
        real = self.end_session()
        self.assertGreater(lifetime_copper(self.user), 0)
        real.delete()
        self.assertEqual(lifetime_copper(self.user), 0)

    def test_reopening_a_finished_session_releases_its_coins_and_finishing_again_re_earns_from_the_corrected_logs(self):
        self.end_session(days_ago=3, reps=10, weight='20')
        session = self.end_session(days_ago=0, reps=10, weight='20')
        first = EarnedSession.objects.get(session=session)
        self.assertNotIn('per_pr', [line['key'] for line in first.lines])

        with self.captureOnCommitCallbacks(execute=True):
            session.datetime_end = None
            session.save()
        self.assertFalse(EarnedSession.objects.filter(session=session).exists())

        with self.captureOnCommitCallbacks(execute=True):
            WorkoutLog.objects.filter(session=session).update(weight=Decimal('25'))
            session.datetime_end = session.datetime_start + datetime.timedelta(minutes=30)
            session.save()
        again = EarnedSession.objects.get(session=session)
        self.assertIn('per_pr', [line['key'] for line in again.lines])
        self.assertEqual(EarnedSession.objects.filter(session=session).count(), 1)

    def test_a_pr_is_priced_from_history_before_the_session(self):
        self.end_session(days_ago=3, reps=10, weight='20')
        better = self.end_session(days_ago=0, reps=12, weight='20')
        self.assertIn('per_pr', [line['key'] for line in EarnedSession.objects.get(session=better).lines])

    def test_rebuild_rewrites_the_same_total(self):
        self.end_session(days_ago=2)
        self.end_session(days_ago=1)
        before = lifetime_copper(self.user)
        self.assertEqual(rebuild_user(self.user), before)

    def test_gym_overrides_price_new_sessions_but_never_reprice_old_ones(self):
        old = self.end_session(days_ago=1)
        old_copper = EarnedSession.objects.get(session=old).copper
        GymEconomyOverride.objects.create(gym=self.gym, section='earn', key='session_complete', value='99999')
        self.assertEqual(effective_economy(self.gym.id)['earn']['session_complete'], 99999)
        new = self.end_session(days_ago=0)
        self.assertGreater(EarnedSession.objects.get(session=new).copper, 99999)
        self.assertEqual(EarnedSession.objects.get(session=old).copper, old_copper)

    def test_purchase_needs_server_earned_coins_whatever_the_client_claims(self):
        price = SHOP['photo_compare_unlock']
        response = self.buy('photo_compare_unlock', price, lifetime_copper=10 ** 9)
        self.assertEqual(response.status_code, 402)
        self.earn_coins(price)
        self.assertEqual(self.buy('photo_compare_unlock', price).status_code, 200)

    def test_purchase_at_the_wrong_price_is_refused_with_the_real_price(self):
        self.earn_coins(SHOP['nutrition_unlock'])
        cheap = self.buy('nutrition_unlock', 1)
        self.assertEqual(cheap.status_code, 409)
        self.assertEqual(cheap.data['price_copper'], SHOP['nutrition_unlock'])
        self.assertFalse(LedgerEntry.objects.filter(user=self.user).exists())

    def test_unknown_items_are_rejected(self):
        self.earn_coins(SHOP['photo_compare_unlock'])
        self.assertEqual(self.buy('free_money', 0).status_code, 400)
        self.assertEqual(self.buy('streak_freeze', 100).status_code, 400)

    def test_store_off_refuses_purchases(self):
        GymEconomyOverride.objects.filter(gym=self.gym, key='coins_spendable').update(value='false')
        price = SHOP['photo_compare_unlock']
        self.earn_coins(price)
        self.assertEqual(self.buy('photo_compare_unlock', price).status_code, 403)

    def test_a_retried_purchase_returns_the_original_and_charges_once(self):
        price = SHOP['photo_compare_unlock']
        self.earn_coins(price)
        entry_id = uuid.uuid4()
        self.assertEqual(self.buy('photo_compare_unlock', price, entry_id=entry_id).status_code, 200)
        self.assertEqual(self.buy('photo_compare_unlock', price, entry_id=entry_id).status_code, 200)
        self.assertEqual(LedgerEntry.objects.filter(user=self.user).count(), 1)

    def test_cups_need_water_and_the_previous_cup_at_the_sheet_price(self):
        cup1 = SHOP['water_cup_base']
        cup2 = cup1 * SHOP['water_cup_2_multiplier']
        self.earn_coins(SHOP['water_unlock'] + cup1 + cup2)
        self.assertEqual(self.buy('water_cup_1', cup1).status_code, 409)
        self.assertEqual(self.buy('water_unlock', SHOP['water_unlock']).status_code, 200)
        self.assertEqual(self.buy('water_cup_2', cup2).data['detail'], 'cup_needs_previous')
        self.assertEqual(self.buy('water_cup_1', cup1).status_code, 200)
        self.assertEqual(self.buy('water_cup_2', cup2).status_code, 200)

    def test_personal_tickets_need_the_unlock_a_valid_price_and_copy_at_the_defined_price(self):
        ticket_price = SHOP['ticket_price_min'] + 500
        self.earn_coins(SHOP['tickets_unlock'] + ticket_price)
        definition = uuid.uuid4()
        self.assertEqual(self.buy(f'ticket_def:{definition}', 0, {'name': 'Cheat meal', 'price_copper': ticket_price}).status_code, 403)
        self.assertEqual(self.buy('tickets_unlock', SHOP['tickets_unlock']).status_code, 200)
        self.assertEqual(self.buy(f'ticket_def:{definition}', 0, {'name': 'x', 'price_copper': 1}).status_code, 400)
        self.assertEqual(self.buy(f'ticket_def:{definition}', 0, {'name': 'Cheat meal', 'price_copper': ticket_price}).status_code, 200)
        self.assertEqual(self.buy(f'ticket:{definition}', ticket_price - 1, {'name': 'Cheat meal'}).status_code, 409)
        self.assertEqual(self.buy(f'ticket:{definition}', ticket_price, {'name': 'Cheat meal'}).status_code, 200)

    def test_balance_reports_server_lifetime_and_spent(self):
        price = SHOP['photo_compare_unlock']
        self.earn_coins(price)
        lifetime = lifetime_copper(self.user)
        self.buy('photo_compare_unlock', price)
        body = self.client.get('/api/v2/ledger/balance/').data
        self.assertEqual(body, {'spent_copper': price, 'lifetime_copper': lifetime, 'balance_copper': lifetime - price})


class EconomySheetTest(APITestCase):
    def setUp(self):
        _reference_data()

    def test_sheet_is_served_to_signed_in_users_only_and_every_number_is_a_non_negative_integer(self):
        self.assertEqual(self.client.get('/api/v2/ledger/economy/').status_code, 403)
        self.client.force_authenticate(User.objects.create_user('lifter', password='x'))
        response = self.client.get('/api/v2/ledger/economy/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['defaults'], DEFAULTS)
        for section in DEFAULTS.values():
            for value in section.values():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    self.assertGreaterEqual(value, 0)
        for section, keys in response.data['options'].items():
            for key, allowed in keys.items():
                self.assertIn(DEFAULTS[section][key], allowed)

    def test_a_matching_etag_revalidates_with_an_empty_304(self):
        self.client.force_authenticate(User.objects.create_user('lifter', password='x'))
        first = self.client.get('/api/v2/ledger/economy/')
        etag = first.headers['ETag']
        self.assertIn('no-cache', first.headers['Cache-Control'])
        again = self.client.get('/api/v2/ledger/economy/', HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(again.status_code, 304)
        self.assertEqual(again.content, b'')
        self.assertEqual(self.client.get('/api/v2/ledger/economy/', HTTP_IF_NONE_MATCH='"stale"').status_code, 200)


class FreePurchaseWithNegativeBalanceTest(LedgerEarningsTestCase):
    def test_a_free_purchase_is_not_blocked_by_a_negative_balance_but_a_paid_one_is(self):
        ticket_price = SHOP['ticket_price_min'] + 500
        self.earn_coins(SHOP['tickets_unlock'])
        self.assertEqual(self.buy('tickets_unlock', SHOP['tickets_unlock']).status_code, 200)
        LedgerEntry.objects.create(id=uuid.uuid4(), user=self.user, kind='purchase', item_key='old_item', cost_copper=10_000_000)
        self.assertLess(self.client.get('/api/v2/ledger/balance/').data['balance_copper'], 0)

        definition = uuid.uuid4()
        self.assertEqual(self.buy(f'ticket_def:{definition}', 0, {'name': 'Cheat meal', 'price_copper': ticket_price}).status_code, 200)
        self.assertEqual(self.buy(f'ticket:{definition}', ticket_price, {'name': 'Cheat meal'}).status_code, 402)


class RetiredCheckInItemsUnlockTest(LedgerEarningsTestCase):
    def test_it_is_no_longer_sold_and_an_earlier_purchase_is_refunded(self):
        self.earn_coins(SHOP['photo_compare_unlock'])
        self.assertEqual(self.buy('checkin_items_unlock', 12_000).data['detail'], 'unknown_item')

        bought = LedgerEntry.objects.create(
            id=uuid.uuid4(), user=self.user, kind='purchase', item_key='checkin_items_unlock', cost_copper=12_000
        )
        response = self.client.post('/api/v2/ledger/refund/', {'purchase_id': str(bought.id)}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get('/api/v2/ledger/entitlements/').data['owned'], {})
