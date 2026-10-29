# -*- coding: utf-8 -*-

# S-202 - a trainer blocks store features per member; the member sees the list and cannot buy a blocked feature.
from wger.companion_ledger import tests_earnings as ledger_tests
from wger.companion_ledger.economy import DEFAULTS

from .models import MemberStoreBlock
from .tests import GymConfigApiTestCase

URL = '/api/v2/trainer/members/{}/store-blocks/'
SHOP = DEFAULTS['shop']


class StoreBlockApiTest(GymConfigApiTestCase):
    def put(self, user, member, blocked):
        return self.as_user(user).put(URL.format(member.id), {'blocked': blocked}, format='json')

    def test_a_trainer_blocks_and_unblocks_features_for_a_member_of_their_gym(self):
        assert self.as_user(self.trainer).get(URL.format(self.member.id)).data == {'blocked': []}
        res = self.put(self.trainer, self.member, ['water_unlock', 'photo_compare_unlock'])
        assert res.status_code == 200 and res.data == {'blocked': ['photo_compare_unlock', 'water_unlock']}
        assert self.as_user(self.member).get('/api/v2/companion/store-blocks/').data == {'blocked': ['photo_compare_unlock', 'water_unlock']}
        assert self.put(self.trainer, self.member, ['water_unlock']).data == {'blocked': ['water_unlock']}
        assert self.put(self.trainer, self.member, []).data == {'blocked': []}
        assert not MemberStoreBlock.objects.exists()

    def test_only_trainers_of_the_same_gym_may_change_it(self):
        assert self.put(self.member, self.member, ['water_unlock']).status_code == 403
        assert self.put(self.outsider_manager, self.member, ['water_unlock']).status_code == 404
        assert not MemberStoreBlock.objects.exists()

    def test_unknown_keys_and_malformed_bodies_are_rejected(self):
        assert self.put(self.trainer, self.member, ['not_a_feature']).status_code == 400
        assert self.put(self.trainer, self.member, ['streak_freeze']).status_code == 400
        res = self.as_user(self.trainer).put(URL.format(self.member.id), {'blocked': 'water_unlock'}, format='json')
        assert res.status_code == 400

    def test_each_change_is_audited(self):
        from .models import MemberAuditEntry

        self.put(self.trainer, self.member, ['water_unlock'])
        entry = MemberAuditEntry.objects.get(action='store_blocks')
        assert entry.target_username == 'member' and entry.detail == 'water_unlock'


class StoreBlockPurchaseTest(ledger_tests.LedgerEarningsTestCase):
    def test_a_blocked_feature_cannot_be_bought_until_it_is_unblocked(self):
        self.earn_coins(SHOP['photo_compare_unlock'])
        block = MemberStoreBlock.objects.create(user=self.user, item_key='photo_compare_unlock')
        res = self.buy('photo_compare_unlock', SHOP['photo_compare_unlock'])
        assert res.status_code == 403 and res.data['detail'] == 'blocked_by_trainer'
        assert self.buy('water_unlock', SHOP['water_unlock']).status_code == 200
        block.delete()
        assert self.buy('photo_compare_unlock', SHOP['photo_compare_unlock']).status_code == 200
