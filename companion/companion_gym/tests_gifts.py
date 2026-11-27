# -*- coding: utf-8 -*-

# S-138 - trainer gifts: free unlocks (revocable only when gifted) and personal tickets with free copies.
import uuid

from wger.companion_ledger.economy import DEFAULTS
from wger.companion_ledger.models import LedgerEntry

from .models import MemberAuditEntry
from .tests import GymConfigApiTestCase

BASE = '/api/v2/trainer/members/{}/gifts/'
SHOP = DEFAULTS['shop']


class GiftApiTest(GymConfigApiTestCase):
    def post(self, path, body, user=None, member=None):
        return self.as_user(user or self.trainer).post(BASE.format((member or self.member).id) + path, body, format='json')

    def entitlements(self):
        return self.as_user(self.member).get('/api/v2/ledger/entitlements/').data['owned']

    def test_a_gifted_unlock_is_owned_free_names_the_giver_and_can_be_revoked(self):
        gift_id = str(uuid.uuid4())
        res = self.post('unlock/', {'id': gift_id, 'item_key': 'water_unlock'})
        assert res.status_code == 200
        feature = res.data['features']['water_unlock']
        assert feature['purchase'] == gift_id and feature['gifted_by_name']
        assert 'water_unlock' in self.entitlements()
        assert self.as_user(self.member).get('/api/v2/ledger/balance/').data['spent_copper'] == 0
        assert self.post('unlock/', {'id': gift_id, 'item_key': 'water_unlock'}).status_code == 200
        assert LedgerEntry.objects.filter(user=self.member, item_key='water_unlock').count() == 1
        assert self.post('unlock/', {'id': str(uuid.uuid4()), 'item_key': 'water_unlock'}).status_code == 409

        res = self.post('revoke/', {'purchase_id': gift_id})
        assert res.status_code == 200 and 'water_unlock' not in res.data['features']
        assert 'water_unlock' not in self.entitlements()
        assert self.post('revoke/', {'purchase_id': gift_id}).status_code == 200
        assert LedgerEntry.objects.filter(user=self.member, kind='refund').count() == 1
        assert MemberAuditEntry.objects.filter(action__in=['gift_unlock', 'gift_revoke']).count() == 2

    def test_a_paid_unlock_cannot_be_revoked(self):
        paid = LedgerEntry.objects.create(id=uuid.uuid4(), user=self.member, kind='purchase', item_key='nutrition_unlock', cost_copper=10)
        res = self.post('revoke/', {'purchase_id': str(paid.id)})
        assert res.status_code == 409 and res.data['detail'] == 'not_a_gift'
        assert self.post('unlock/', {'id': str(uuid.uuid4()), 'item_key': 'nutrition_unlock'}).status_code == 409

    def test_a_ticket_is_defined_for_the_member_with_free_copies_without_their_ticket_creator(self):
        def_id = str(uuid.uuid4())
        body = {'id': def_id, 'name': ' Smoothie ', 'price_copper': SHOP['ticket_price_min'], 'copies': 3}
        res = self.post('ticket/', body)
        assert res.status_code == 200
        assert res.data['tickets'] == [{'id': def_id, 'name': 'Smoothie', 'price_copper': SHOP['ticket_price_min'], 'gifted': True, 'copies': 3}]
        assert self.post('ticket/', body).data['tickets'][0]['copies'] == 3
        copies = LedgerEntry.objects.filter(user=self.member, item_key=f'ticket:{def_id}')
        assert copies.count() == 3 and all(c.cost_copper == 0 and c.meta['name'] == 'Smoothie' for c in copies)

        more = {'id': str(uuid.uuid4()), 'def_id': def_id, 'copies': 2}
        assert self.post('copies/', more).data['tickets'][0]['copies'] == 5
        assert self.post('copies/', more).data['tickets'][0]['copies'] == 5
        assert self.post('copies/', {'id': str(uuid.uuid4()), 'def_id': str(uuid.uuid4()), 'copies': 1}).status_code == 404

    def test_ticket_rules_match_the_members_own(self):
        bad = [
            {'name': '', 'price_copper': SHOP['ticket_price_min']},
            {'name': 'x' * 41, 'price_copper': SHOP['ticket_price_min']},
            {'name': 'Ok', 'price_copper': SHOP['ticket_price_min'] - 1},
            {'name': 'Ok', 'price_copper': SHOP['ticket_price_max'] + 1},
            {'name': 'Ok', 'price_copper': SHOP['ticket_price_min'], 'copies': 21},
        ]
        for body in bad:
            assert self.post('ticket/', {'id': str(uuid.uuid4()), **body}).status_code == 400, body
        for _ in range(SHOP['ticket_max_defined']):
            assert self.post('ticket/', {'id': str(uuid.uuid4()), 'name': 'T', 'price_copper': SHOP['ticket_price_min']}).status_code == 200
        res = self.post('ticket/', {'id': str(uuid.uuid4()), 'name': 'T', 'price_copper': SHOP['ticket_price_min']})
        assert res.status_code == 409 and res.data['detail'] == 'ticket_cap'

    def test_only_trainers_of_the_members_gym(self):
        body = {'id': str(uuid.uuid4()), 'item_key': 'water_unlock'}
        assert self.post('unlock/', body, user=self.member).status_code == 403
        assert self.post('unlock/', body, user=self.outsider_manager).status_code == 404
        assert self.as_user(self.member).get(BASE.format(self.member.id)).status_code == 403
        assert not LedgerEntry.objects.exists()
