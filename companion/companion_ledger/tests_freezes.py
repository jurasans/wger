# -*- coding: utf-8 -*-

# S-134 - the coin streak freeze: bought, held, consumed automatically for one gap, never by hand.
import datetime
import uuid

from django.utils import timezone

from wger.companion_gym.models import GymEconomyOverride

from . import freezes
from .accrual import accrue_session, rebuild_user
from .models import EarnedSession, LedgerEntry
from .economy import DEFAULTS
from .tests_earnings import LedgerEarningsTestCase

FREEZE_PRICE = DEFAULTS['shop']['streak_saver']


class StreakFreezeTest(LedgerEarningsTestCase):
    def setUp(self):
        super().setUp()
        # A single session must fund a freeze, otherwise earning enough would add sessions that change the streaks under test.
        GymEconomyOverride.objects.create(gym=self.gym, section='earn', key='per_logged_set', value=str(FREEZE_PRICE))

    def buy_freeze(self):
        return self.buy('streak_saver', FREEZE_PRICE)

    def streak_of(self, session):
        return EarnedSession.objects.get(session=session).streak_length

    def test_a_held_freeze_bridges_the_gap_that_would_have_reset_the_streak_and_is_used_up(self):
        self.end_session(days_ago=10)
        self.assertEqual(self.buy_freeze().status_code, 200)
        self.assertEqual(freezes.held_count(self.user), 1)

        session = self.end_session(days_ago=0)

        self.assertEqual(self.streak_of(session), 2)
        consumed = LedgerEntry.objects.get(user=self.user, kind='consume', item_key='streak_saver')
        self.assertEqual(consumed.meta['covers'], EarnedSession.objects.get(session=session).session_date)
        self.assertEqual(freezes.held_count(self.user), 0)

    def test_without_a_freeze_the_same_gap_resets_the_streak(self):
        self.end_session(days_ago=10)
        self.assertEqual(self.streak_of(self.end_session(days_ago=0)), 1)

    def test_a_gap_inside_the_grace_window_keeps_the_freeze(self):
        self.end_session(days_ago=3)
        self.buy_freeze()
        self.assertEqual(self.streak_of(self.end_session(days_ago=1)), 2)
        self.assertEqual(freezes.held_count(self.user), 1)

    def test_a_freeze_bought_after_the_gap_does_not_reach_back_into_history(self):
        self.end_session(days_ago=14)
        session = self.end_session(days_ago=7)
        self.buy_freeze()

        rebuild_user(self.user)

        self.assertEqual(self.streak_of(session), 1)
        self.assertEqual(freezes.held_count(self.user), 1)

    def test_each_freeze_covers_one_gap_and_replaying_the_accrual_changes_nothing(self):
        self.end_session(days_ago=20)
        self.buy_freeze()
        # Back-date the purchase so it already existed at the first gap (a purchase's own time is always "now").
        LedgerEntry.objects.filter(user=self.user, kind='purchase', item_key='streak_saver').update(
            at=timezone.now() - datetime.timedelta(days=15)
        )
        first = self.end_session(days_ago=10)
        second = self.end_session(days_ago=0)
        self.assertEqual((self.streak_of(first), self.streak_of(second)), (2, 1))
        accrue_session(first)
        rebuild_user(self.user)
        self.assertEqual(LedgerEntry.objects.filter(user=self.user, kind='consume', item_key='streak_saver').count(), 1)
        self.assertEqual(freezes.held_count(self.user), 0)

    def test_buying_is_capped_at_the_most_that_can_be_held(self):
        self.earn_coins(2 * FREEZE_PRICE)
        self.assertEqual(self.buy_freeze().status_code, 200)
        self.assertEqual(self.buy_freeze().status_code, 200)
        third = self.buy_freeze()
        self.assertEqual(third.status_code, 409)
        self.assertEqual(third.data['detail'], 'freeze_cap')

    def test_cancelling_the_session_that_used_a_freeze_gives_it_back(self):
        self.end_session(days_ago=10)
        self.buy_freeze()
        session = self.end_session(days_ago=0)
        self.assertEqual(freezes.held_count(self.user), 0)

        session.delete()

        self.assertEqual(freezes.held_count(self.user), 1)

    def test_a_freeze_cannot_be_used_by_hand(self):
        self.end_session(days_ago=3)
        self.buy_freeze()
        response = self.client.post('/api/v2/ledger/consume/', {'id': str(uuid.uuid4()), 'item_key': 'streak_saver'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(freezes.held_count(self.user), 1)
