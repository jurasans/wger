# -*- coding: utf-8 -*-

# wger-companion S-24 - the gym-scoped trainer read and consume of members' trainer-consumable items.
import uuid

from django.contrib.auth.models import Group, Permission, User
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language
from wger.gym.models import Gym

from .models import LedgerEntry

TICKET = 'ticket:abc'


def _user(name, gym, *codenames):
    user = User.objects.create_user(name, password='x')
    user.userprofile.gym = gym
    user.userprofile.save()
    if codenames:
        # Gym.objects.get_members excludes staff by group permission, so staff get theirs through a group.
        group = Group.objects.create(name=f'{name}-group')
        group.permissions.add(*Permission.objects.filter(codename__in=codenames))
        user.groups.add(group)
    return user


def _buy(user, item_key=TICKET, consumable=True, name='Massage'):
    meta = {'name': name, 'trainer_consumable': True} if consumable else {'name': name}
    return LedgerEntry.objects.create(
        id=uuid.uuid4(), user=user, kind=LedgerEntry.Kind.PURCHASE, item_key=item_key, cost_copper=100, meta=meta
    )


class GymConsumablesTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.gym = Gym.objects.create(name='Home gym')
        self.other_gym = Gym.objects.create(name='Other gym')
        self.trainer = _user('trainer', self.gym, 'gym_trainer')
        self.manager = _user('manager', self.gym, 'manage_gym')
        self.member = _user('member', self.gym)
        self.member2 = _user('member2', self.gym)
        self.outsider = _user('outsider', self.other_gym)

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def read(self, user):
        return self.as_user(user).get('/api/v2/ledger/gym-consumables/')

    def consume(self, user, member, item_key=TICKET, entry_id=None):
        return self.as_user(user).post(
            '/api/v2/ledger/gym-consume/',
            {'id': str(entry_id or uuid.uuid4()), 'member_id': member.id, 'item_key': item_key},
            format='json',
        )


class ReadTestCase(GymConsumablesTestCase):
    def test_lists_only_unconsumed_trainer_consumable_items_of_this_gyms_members(self):
        _buy(self.member)
        _buy(self.member, consumable=False, item_key='ticket:personal')
        _buy(self.outsider)
        body = self.read(self.trainer).json()
        self.assertEqual([m['id'] for m in body['members']], [self.member.id])
        self.assertEqual(body['members'][0]['items'][0]['item_key'], TICKET)
        self.assertEqual(body['members'][0]['items'][0]['remaining'], 1)
        self.assertEqual(body['members'][0]['items'][0]['name'], 'Massage')

    def test_a_consumed_copy_leaves_the_list_and_remaining_counts_the_rest(self):
        _buy(self.member)
        _buy(self.member)
        self.assertEqual(self.read(self.manager).json()['members'][0]['items'][0]['remaining'], 2)
        self.consume(self.trainer, self.member)
        self.assertEqual(self.read(self.trainer).json()['members'][0]['items'][0]['remaining'], 1)
        self.consume(self.trainer, self.member)
        self.assertEqual(self.read(self.trainer).json()['members'], [])

    def test_members_are_ordered_oldest_unconsumed_first(self):
        _buy(self.member2)
        _buy(self.member)
        self.assertEqual([m['id'] for m in self.read(self.trainer).json()['members']], [self.member2.id, self.member.id])

    def test_a_plain_member_is_refused(self):
        self.assertEqual(self.read(self.member).status_code, 403)


class ConsumeTestCase(GymConsumablesTestCase):
    def test_records_who_consumed_on_the_members_own_ledger(self):
        _buy(self.member)
        entry_id = uuid.uuid4()
        self.assertEqual(self.consume(self.trainer, self.member, entry_id=entry_id).status_code, 200)
        entry = LedgerEntry.objects.get(id=entry_id)
        self.assertEqual((entry.user, entry.kind, entry.cost_copper), (self.member, LedgerEntry.Kind.CONSUME, 0))
        self.assertEqual(entry.meta['consumed_by'], self.trainer.id)

    def test_nothing_held_is_a_conflict_and_writes_nothing(self):
        _buy(self.member, consumable=False)
        self.assertEqual(self.consume(self.trainer, self.member).status_code, 409)
        self.assertFalse(LedgerEntry.objects.filter(kind=LedgerEntry.Kind.CONSUME).exists())

    def test_the_last_copy_cannot_be_consumed_twice(self):
        _buy(self.member)
        self.assertEqual(self.consume(self.trainer, self.member).status_code, 200)
        self.assertEqual(self.consume(self.trainer, self.member).status_code, 409)

    def test_a_retry_with_the_same_id_replays_instead_of_consuming_another_copy(self):
        _buy(self.member)
        _buy(self.member)
        entry_id = uuid.uuid4()
        self.consume(self.trainer, self.member, entry_id=entry_id)
        self.assertEqual(self.consume(self.trainer, self.member, entry_id=entry_id).status_code, 200)
        self.assertEqual(LedgerEntry.objects.filter(kind=LedgerEntry.Kind.CONSUME).count(), 1)

    def test_another_gyms_member_is_not_found(self):
        _buy(self.outsider)
        self.assertEqual(self.consume(self.trainer, self.outsider).status_code, 404)

    def test_a_plain_member_cannot_consume_even_their_own(self):
        _buy(self.member2)
        self.assertEqual(self.consume(self.member2, self.member2).status_code, 403)


class RefundTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.user = User.objects.create_user('refunded', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _refund(self, purchase):
        return self.client.post('/api/v2/ledger/refund/', {'purchase_id': str(purchase.id)}, format='json')

    def test_credits_exactly_the_purchases_cost_and_lowers_spent(self):
        freeze = _buy(self.user, 'streak_freeze', consumable=False)
        _buy(self.user, 'water_unlock', consumable=False)
        response = self._refund(freeze)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.data['kind'], response.data['cost_copper']), ('refund', 100))
        self.assertEqual(self.client.get('/api/v2/ledger/balance/').data['spent_copper'], 100)

    def test_a_retry_replays_the_same_refund_and_credits_once(self):
        freeze = _buy(self.user, 'streak_freeze', consumable=False)
        first = self._refund(freeze)
        second = self._refund(freeze)
        self.assertEqual(first.data['id'], second.data['id'])
        self.assertEqual(LedgerEntry.objects.filter(kind='refund').count(), 1)
        self.assertEqual(self.client.get('/api/v2/ledger/balance/').data['spent_copper'], 0)

    def test_a_consumed_freeze_is_refunded_too(self):
        freeze = _buy(self.user, 'streak_freeze', consumable=False)
        LedgerEntry.objects.create(id=uuid.uuid4(), user=self.user, kind='consume', item_key='streak_freeze', cost_copper=0)
        self.assertEqual(self._refund(freeze).status_code, 200)

    def test_someone_elses_purchase_is_forbidden_and_writes_nothing(self):
        other = User.objects.create_user('other', password='x')
        theirs = _buy(other, 'streak_freeze', consumable=False)
        self.assertEqual(self._refund(theirs).status_code, 403)
        self.assertFalse(LedgerEntry.objects.filter(kind='refund').exists())

    def test_an_item_still_on_sale_is_not_refundable(self):
        kept = _buy(self.user, 'water_unlock', consumable=False)
        self.assertEqual(self._refund(kept).status_code, 409)
        self.assertFalse(LedgerEntry.objects.filter(kind='refund').exists())

    def test_unknown_or_malformed_purchase_ids(self):
        self.assertEqual(self.client.post('/api/v2/ledger/refund/', {'purchase_id': str(uuid.uuid4())}, format='json').status_code, 404)
        self.assertEqual(self.client.post('/api/v2/ledger/refund/', {'purchase_id': 'nope'}, format='json').status_code, 400)


class RedeemedPushTestCase(GymConsumablesTestCase):
    def test_consuming_a_members_ticket_notifies_the_member_with_the_item_name(self):
        from unittest import mock

        _buy(self.member)
        with mock.patch('wger.companion_push.service.notify') as notify, self.captureOnCommitCallbacks(execute=True):
            with mock.patch('threading.Thread') as thread:
                thread.side_effect = lambda target, args, daemon: mock.Mock(start=lambda: target(*args))
                self.assertEqual(self.consume(self.trainer, self.member).status_code, 200)
        notify.assert_called_once()
        user, kind, title, body, url, _tag = notify.call_args.args
        self.assertEqual((user, kind, url), (self.member, 'ticket_redeemed', '/go/store?tab=inventory'))
        self.assertIn('Massage', body)

    def test_a_refused_consume_notifies_nobody(self):
        from unittest import mock

        with mock.patch('wger.companion_push.service.notify') as notify, self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.consume(self.trainer, self.member).status_code, 409)
        notify.assert_not_called()
