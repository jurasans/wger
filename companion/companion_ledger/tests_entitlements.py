# -*- coding: utf-8 -*-

# S-126 - entitlements computed from purchases and refunds, with the legacy pack membership as data.
import uuid

from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language

from .entitlements import LEGACY_PACKS, entitlements_for
from .models import LedgerEntry

URL = '/api/v2/ledger/entitlements/'


class EntitlementsTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.user = User.objects.create_user('lifter', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def buy(self, key, user=None):
        return LedgerEntry.objects.create(id=uuid.uuid4(), user=user or self.user, kind='purchase', item_key=key, cost_copper=1)

    def test_a_feature_is_owned_by_its_own_purchase(self):
        purchase = self.buy('photo_compare_unlock')
        owned = self.client.get(URL).data['owned']
        self.assertEqual(owned, {'photo_compare_unlock': {'via': 'photo_compare_unlock', 'purchase': str(purchase.id)}})

    def test_a_legacy_pack_grants_every_member_and_nothing_else(self):
        self.buy('stats_unlock')
        owned = set(self.client.get(URL).data['owned'])
        self.assertEqual(owned, set(LEGACY_PACKS['stats_unlock']))
        self.assertTrue(all(v['via'] == 'stats_unlock' for v in self.client.get(URL).data['owned'].values()))

    def test_an_own_purchase_is_the_reason_shown_even_when_a_pack_also_grants_it(self):
        self.buy('stats_unlock')
        self.buy('stats_prs_unlock')
        self.assertEqual(entitlements_for(self.user)['stats_prs_unlock']['via'], 'stats_prs_unlock')

    def test_a_refunded_purchase_grants_nothing(self):
        pack = self.buy('routine_tools_unlock')
        LedgerEntry.objects.create(
            id=uuid.uuid4(), user=self.user, kind='refund', item_key='routine_tools_unlock', cost_copper=1, meta={'refund_of': str(pack.id)}
        )
        self.assertEqual(self.client.get(URL).data['owned'], {})

    def test_unknown_keys_cups_and_tickets_grant_nothing_and_other_users_are_isolated(self):
        self.buy('mystery_gadget_unlock')
        self.buy('water_cup_1')
        self.buy('supporter_star')
        other = User.objects.create_user('other', password='x')
        self.buy('stats_alltime_unlock', user=other)
        self.assertEqual(self.client.get(URL).data['owned'], {})
        self.assertEqual(APIClient().get(URL).status_code, 403)
