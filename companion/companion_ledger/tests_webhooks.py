# -*- coding: utf-8 -*-

# S-130 - ticket webhooks: who may configure them, what a consumption queues, and how delivery retries.
import json
import uuid
from datetime import timedelta
from unittest import mock

import requests
from django.test import override_settings
from django.utils import timezone

from wger.companion_gym.models import GymTicketDefinition
from wger.companion_gym.tests import GymConfigApiTestCase

from . import webhooks
from .models import LedgerEntry, TicketWebhook, WebhookDelivery

PUBLIC = [(2, 1, 6, '', ('93.184.216.34', 443))]
HOOK = 'https://hooks.example.com/in'


def public_dns():
    return mock.patch('wger.companion_ledger.webhooks.socket.getaddrinfo', return_value=PUBLIC)


def reply(status_code):
    response = mock.Mock()
    response.status_code = status_code
    return response


class WebhookTestCase(GymConfigApiTestCase):
    def setUp(self):
        super().setUp()
        self.definition = GymTicketDefinition.objects.create(gym=self.gym, name='Massage', description='30 min', price_copper=500)
        self.def_id = str(self.definition.id)

    def url(self, def_id=None):
        return f'/api/v2/ledger/ticket-webhooks/{def_id or self.def_id}/'

    def put(self, user, body, def_id=None):
        with public_dns():
            return self.as_user(user).put(self.url(def_id), body, format='json')

    def personal_ticket(self, user):
        def_id = str(uuid.uuid4())
        LedgerEntry.objects.create(
            id=uuid.uuid4(), user=user, kind='purchase', item_key=f'ticket_def:{def_id}', cost_copper=0,
            meta={'name': 'My treat', 'price_copper': 1000},
        )
        return def_id

    def consume(self, user, def_id, meta=None):
        return LedgerEntry.objects.create(
            id=uuid.uuid4(), user=user, kind='consume', item_key=f'ticket:{def_id}', cost_copper=0, meta=meta
        )


class WebhookConfigTest(WebhookTestCase):
    def test_gym_ticket_webhooks_are_for_staff_only(self):
        self.assertEqual(self.put(self.member, {'url': HOOK}).status_code, 403)
        self.assertEqual(self.as_user(self.member).get(self.url()).status_code, 403)
        self.assertEqual(self.put(self.trainer, {'url': HOOK}).status_code, 200)
        self.assertEqual(self.put(self.manager, {'url': HOOK + '2'}).data['url'], HOOK + '2')

    def test_another_gyms_staff_cannot_see_or_change_it(self):
        self.put(self.manager, {'url': HOOK})
        self.assertEqual(self.as_user(self.outsider_manager).get(self.url()).status_code, 404)
        self.assertEqual(self.put(self.outsider_manager, {'url': HOOK}).status_code, 404)

    def test_the_owner_and_their_trainers_configure_a_personal_ticket_and_nobody_else_can(self):
        def_id = self.personal_ticket(self.member)
        self.assertEqual(self.put(self.member, {'url': HOOK}, def_id).status_code, 200)
        self.assertEqual(self.put(self.trainer, {'url': HOOK + '2'}, def_id).data['url'], HOOK + '2')
        self.assertEqual(self.as_user(self.manager).get(self.url(def_id)).status_code, 200)
        self.assertEqual(self.as_user(self.outsider_manager).get(self.url(def_id)).status_code, 404)
        self.assertEqual(self.put(self.outsider_manager, {'url': HOOK}, def_id).status_code, 404)

    def test_a_webhook_a_trainer_sets_up_belongs_to_the_member_and_fires_for_them(self):
        def_id = self.personal_ticket(self.member)
        self.put(self.trainer, {'url': HOOK}, def_id)
        self.assertEqual(TicketWebhook.objects.get().owner, self.member)
        self.consume(self.member, def_id)
        self.assertEqual(WebhookDelivery.objects.get().payload['ticket']['price_silver'], 10)

    def test_a_deleted_personal_ticket_has_no_webhook(self):
        def_id = self.personal_ticket(self.member)
        LedgerEntry.objects.create(id=uuid.uuid4(), user=self.member, kind='purchase', item_key=f'ticket_del:{def_id}', cost_copper=0)
        self.assertEqual(self.put(self.member, {'url': HOOK}, def_id).status_code, 404)

    def test_get_before_configuring_says_so_and_returns_the_secret_after(self):
        self.assertFalse(self.as_user(self.manager).get(self.url()).data['configured'])
        created = self.put(self.manager, {'url': HOOK}).data
        self.assertTrue(created['secret'])
        again = self.as_user(self.manager).get(self.url()).data
        self.assertEqual(again['secret'], created['secret'])
        regenerated = self.put(self.manager, {'regenerate_secret': True}).data
        self.assertNotEqual(regenerated['secret'], created['secret'])

    def test_the_body_template_is_validated_and_clearing_it_restores_the_default(self):
        self.put(self.manager, {'url': HOOK})
        for template, code in (
            ('{"a": "{{nope}}"}', 'body_unknown_variable'),
            ('not json {{member.username}}', 'body_invalid_json'),
            ('x' * 4001, 'body_too_long'),
        ):
            response = self.put(self.manager, {'body_template': template})
            self.assertEqual((response.status_code, response.data['detail']), (400, code))
        saved = self.put(self.manager, {'body_template': '{"text": "{{member.username}}"}'}).data
        self.assertEqual(saved['body_template'], '{"text": "{{member.username}}"}')
        self.assertIn('ticket.name', saved['body_variables'])
        self.assertEqual(json.loads(webhooks.render_template(saved['default_body_template'], webhooks.SAMPLE_PAYLOAD)), webhooks.SAMPLE_PAYLOAD)
        self.assertEqual(self.put(self.manager, {'body_template': ''}).data['body_template'], '')

    def test_custom_headers_are_validated_and_saved(self):
        self.put(self.manager, {'url': HOOK})
        for headers in ({'X-Companion-Signature': 'x'}, {'Host': 'x'}, {'bad name': 'x'}, {'A': 'x' + chr(10) + 'y'}, {f'H{i}': 'v' for i in range(11)}, ['A']):
            self.assertEqual(self.put(self.manager, {'headers': headers}).status_code, 400)
        saved = self.put(self.manager, {'headers': {'Authorization': 'Bearer abc', 'X-Env': 'prod'}}).data
        self.assertEqual(saved['headers'], {'Authorization': 'Bearer abc', 'X-Env': 'prod'})
        self.assertEqual(self.put(self.manager, {'headers': {}}).data['headers'], {})

    def test_url_is_required_and_must_be_http_to_a_public_host(self):
        self.assertEqual(self.put(self.manager, {}).data['detail'], 'url_required')
        self.assertEqual(self.put(self.manager, {'url': 'ftp://hooks.example.com/x'}).data['detail'], 'url_scheme')
        self.assertEqual(self.put(self.manager, {'url': 'https://user:pw@hooks.example.com/x'}).data['detail'], 'url_credentials')
        for private in ('http://127.0.0.1/x', 'http://localhost/x', 'http://169.254.169.254/latest', 'http://10.0.0.5/x', 'http://[::1]/x'):
            response = self.as_user(self.manager).put(self.url(), {'url': private}, format='json')
            self.assertEqual((response.status_code, response.data['detail']), (400, 'url_private'), private)

    @override_settings(COMPANION_WEBHOOK_ALLOW_PRIVATE=True)
    def test_the_instance_admin_can_allow_private_targets(self):
        response = self.as_user(self.manager).put(self.url(), {'url': 'http://192.168.1.20:8123/api/webhook/x'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['private_targets_allowed'])

    def test_delete_removes_it(self):
        self.put(self.manager, {'url': HOOK})
        self.assertEqual(self.as_user(self.manager).delete(self.url()).status_code, 204)
        self.assertEqual(TicketWebhook.objects.count(), 0)

    def test_members_only_learn_that_a_gym_ticket_has_a_webhook(self):
        self.put(self.manager, {'url': HOOK})
        rows = self.as_user(self.member).get('/api/v2/gym/ticket-definitions/').data
        self.assertEqual(rows[0]['has_webhook'], True)
        self.assertNotIn('url', rows[0])
        self.assertNotIn('secret', rows[0])
        self.put(self.manager, {'enabled': False})
        self.assertFalse(self.as_user(self.member).get('/api/v2/gym/ticket-definitions/').data[0]['has_webhook'])


class WebhookQueueTest(WebhookTestCase):
    def test_a_consumption_queues_exactly_one_delivery_with_the_payload(self):
        self.put(self.manager, {'url': HOOK})
        entry = self.consume(self.member, self.def_id)
        delivery = WebhookDelivery.objects.get()
        self.assertEqual(delivery.consume_id, entry.id)
        payload = delivery.payload
        self.assertEqual(payload['event'], 'ticket.consumed')
        self.assertIs(payload['test'], False)
        self.assertIn('"test": {{test}}', webhooks.default_template())
        self.assertEqual(payload['delivery_id'], str(delivery.id))
        self.assertEqual(
            payload['ticket'],
            {'id': self.def_id, 'scope': 'gym', 'name': 'Massage', 'description': '30 min', 'price_copper': 500, 'price_silver': 5},
        )
        self.assertEqual(payload['member'], {'id': self.member.id, 'username': 'member'})
        self.assertEqual(payload['consumed_by'], payload['member'])
        entry.save()
        self.assertEqual(WebhookDelivery.objects.count(), 1)

    def test_a_trainer_consuming_for_a_member_is_named_in_the_payload(self):
        self.put(self.manager, {'url': HOOK})
        LedgerEntry.objects.create(
            id=uuid.uuid4(), user=self.member, kind='purchase', item_key=f'ticket:{self.def_id}', cost_copper=500,
            meta={'name': 'Massage', 'trainer_consumable': True},
        )
        response = self.as_user(self.trainer).post(
            '/api/v2/ledger/gym-consume/',
            {'id': str(uuid.uuid4()), 'item_key': f'ticket:{self.def_id}', 'member_id': self.member.id},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        payload = WebhookDelivery.objects.get().payload
        self.assertEqual(payload['member']['username'], 'member')
        self.assertEqual(payload['consumed_by'], {'id': self.trainer.id, 'username': 'trainer'})

    def test_a_personal_ticket_fires_for_its_owner_with_their_ticket_name(self):
        def_id = self.personal_ticket(self.member)
        self.put(self.member, {'url': HOOK}, def_id)
        self.consume(self.member, def_id)
        delivery = WebhookDelivery.objects.get()
        self.assertEqual(
            delivery.payload['ticket'],
            {'id': def_id, 'scope': 'personal', 'name': 'My treat', 'description': '', 'price_copper': 1000, 'price_silver': 10},
        )

    def test_a_purchase_fires_only_when_selected_and_a_gift_never_does(self):
        self.put(self.manager, {'url': HOOK})
        buy = lambda meta=None: LedgerEntry.objects.create(
            id=uuid.uuid4(), user=self.member, kind='purchase', item_key=f'ticket:{self.def_id}', cost_copper=500, meta=meta
        )
        buy()
        self.assertEqual(WebhookDelivery.objects.count(), 0)
        self.assertEqual(self.put(self.manager, {'events': ['ticket.purchased', 'nope']}).data, {'detail': 'events_invalid'})
        self.assertEqual(self.put(self.manager, {'events': []}).status_code, 400)
        response = self.put(self.manager, {'events': ['ticket.purchased', 'ticket.consumed']})
        self.assertEqual(response.data['events'], ['ticket.consumed', 'ticket.purchased'])
        entry = buy()
        delivery = WebhookDelivery.objects.get()
        self.assertEqual((delivery.consume_id, delivery.payload['event']), (entry.id, 'ticket.purchased'))
        buy({'gifted_by': self.trainer.id})
        self.consume(self.member, self.def_id)
        self.assertEqual(
            sorted(WebhookDelivery.objects.values_list('payload__event', flat=True)), ['ticket.consumed', 'ticket.purchased']
        )
        self.put(self.manager, {'events': ['ticket.purchased']})
        self.consume(self.member, self.def_id)
        self.assertEqual(WebhookDelivery.objects.count(), 2)

    def test_no_delivery_without_a_webhook_or_when_disabled_or_for_other_tickets(self):
        self.consume(self.member, self.def_id)
        self.put(self.manager, {'url': HOOK, 'enabled': False})
        self.consume(self.member, self.def_id)
        self.put(self.manager, {'enabled': True})
        self.consume(self.member, str(uuid.uuid4()))
        LedgerEntry.objects.create(id=uuid.uuid4(), user=self.member, kind='purchase', item_key=f'ticket:{self.def_id}', cost_copper=1)
        self.assertEqual(WebhookDelivery.objects.count(), 0)

    def test_a_gym_webhook_does_not_fire_for_someone_outside_the_gym(self):
        self.put(self.manager, {'url': HOOK})
        self.consume(self.outsider_manager, self.def_id)
        self.assertEqual(WebhookDelivery.objects.count(), 0)


class WebhookDeliveryTest(WebhookTestCase):
    def setUp(self):
        super().setUp()
        self.put(self.manager, {'url': HOOK})
        self.consume(self.member, self.def_id)
        self.delivery = WebhookDelivery.objects.get()

    def make_due(self):
        WebhookDelivery.objects.filter(pk=self.delivery.pk).update(next_attempt_at=timezone.now() - timedelta(seconds=1))

    def attempt(self, *results):
        calls = []

        def post(url, **kwargs):
            calls.append((url, kwargs))
            result = results[len(calls) - 1]
            if isinstance(result, Exception):
                raise result
            return reply(result)

        with public_dns(), mock.patch('wger.companion_ledger.webhooks.requests.post', side_effect=post):
            done = webhooks.attempt(self.delivery.pk)
        self.delivery.refresh_from_db()
        return done, calls

    def test_a_test_call_uses_the_saved_settings_and_records_nothing(self):
        self.put(self.manager, {'body_template': '{"silver": {{ticket.price_silver}}, "event": "{{event}}", "test": {{test}}}', 'success_statuses': [302]})
        test_url = self.url() + 'test/'
        with public_dns(), mock.patch('wger.companion_ledger.webhooks.requests.post', return_value=reply(302)) as post:
            response = self.as_user(self.manager).post(test_url, {}, format='json')
        self.assertEqual(response.data, {'ok': True, 'status': 302, 'error': ''})
        self.assertEqual(json.loads(post.call_args.kwargs['data']), {'silver': 5, 'event': 'ticket.consumed', 'test': True})
        with public_dns(), mock.patch('wger.companion_ledger.webhooks.requests.post', return_value=reply(302)) as post:
            self.as_user(self.manager).post(test_url, {'event': 'ticket.purchased'}, format='json')
        self.assertEqual(json.loads(post.call_args.kwargs['data'])['event'], 'ticket.purchased')
        self.assertEqual(self.as_user(self.manager).post(test_url, {'event': 'nope'}, format='json').status_code, 400)
        self.assertEqual(WebhookDelivery.objects.count(), 1)
        with public_dns(), mock.patch('wger.companion_ledger.webhooks.requests.post', return_value=reply(500)):
            self.assertEqual(self.as_user(self.manager).post(test_url, {}, format='json').data['error'], 'http_500')
        self.assertEqual(self.as_user(self.member).post(test_url, {}, format='json').status_code, 403)

    def test_a_200_delivers_once_with_a_verifiable_signature_and_no_redirects(self):
        done, calls = self.attempt(200)
        self.assertEqual(self.delivery.state, 'delivered')
        self.assertEqual((self.delivery.attempts, self.delivery.last_status), (1, 200))
        url, kwargs = calls[0]
        self.assertEqual(url, HOOK)
        self.assertFalse(kwargs['allow_redirects'])
        secret = TicketWebhook.objects.get().secret
        self.assertEqual(kwargs['headers']['X-Companion-Signature'], webhooks.sign(secret, kwargs['data']))
        self.assertEqual(kwargs['headers']['X-Companion-Delivery'], str(self.delivery.id))
        self.assertEqual(json.loads(kwargs['data'])['delivery_id'], str(self.delivery.id))
        with public_dns(), mock.patch('wger.companion_ledger.webhooks.requests.post') as post:
            webhooks.deliver_due()
        post.assert_not_called()

    def test_a_302_is_a_failure_by_default_and_a_success_once_it_is_selected(self):
        done, _ = self.attempt(302)
        self.assertEqual(self.delivery.state, 'pending')
        self.assertEqual(self.delivery.last_error, 'http_302')
        response = self.put(self.manager, {'success_statuses': [200, 302]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success_statuses'], [200, 302])
        self.make_due()
        self.attempt(302)
        self.assertEqual(self.delivery.state, 'delivered')
        self.assertEqual(self.delivery.last_status, 302)

    def test_only_selected_statuses_count_and_the_list_must_be_valid(self):
        self.put(self.manager, {'success_statuses': [302]})
        self.attempt(200)
        self.assertEqual(self.delivery.state, 'pending')
        for bad in ([], [500], ['x'], 'ok', [200, 999]):
            self.assertEqual(self.put(self.manager, {'success_statuses': bad}).status_code, 400, bad)

    def test_a_body_template_is_rendered_with_json_escaped_values_and_signed(self):
        self.put(self.manager, {'body_template': '{"text": "{{member.username}} used {{ticket.name}}", "user": {{member.id}}}'})
        done, calls = self.attempt(200)
        data = calls[0][1]['data']
        self.assertEqual(json.loads(data), {'text': f'{self.member.username} used Massage', 'user': self.member.id})
        secret = TicketWebhook.objects.get().secret
        self.assertEqual(calls[0][1]['headers']['X-Companion-Signature'], webhooks.sign(secret, data))

    def test_custom_headers_are_sent_but_cannot_replace_the_signature(self):
        self.put(self.manager, {'headers': {'Authorization': 'Bearer abc', 'Content-Type': 'application/vnd.x+json'}})
        done, calls = self.attempt(200)
        headers = calls[0][1]['headers']
        self.assertEqual((headers['Authorization'], headers['Content-Type']), ('Bearer abc', 'application/vnd.x+json'))
        self.assertEqual(headers['X-Companion-Delivery'], str(self.delivery.id))

    def test_anything_but_200_retries_with_backoff_until_it_answers_200(self):
        self.attempt(500)
        self.assertEqual((self.delivery.state, self.delivery.attempts, self.delivery.last_status, self.delivery.last_error), ('pending', 1, 500, 'http_500'))
        wait = (self.delivery.next_attempt_at - timezone.now()).total_seconds()
        self.assertTrue(20 < wait <= 30, wait)

        done, _ = self.attempt(200)
        self.assertIsNone(done)
        self.make_due()
        self.attempt(204)
        self.assertEqual((self.delivery.state, self.delivery.attempts), ('pending', 2))
        self.make_due()
        self.attempt(requests.ConnectionError())
        self.assertEqual((self.delivery.state, self.delivery.last_error), ('pending', 'ConnectionError'))
        self.make_due()
        self.attempt(200)
        self.assertEqual((self.delivery.state, self.delivery.attempts), ('delivered', 4))

    def test_backoff_doubles_up_to_an_hour(self):
        self.assertEqual([webhooks.backoff_seconds(n) for n in (1, 2, 3, 4, 8, 20)], [30, 60, 120, 240, 3600, 3600])

    def test_it_gives_up_after_three_days_and_a_manual_retry_starts_again(self):
        WebhookDelivery.objects.filter(pk=self.delivery.pk).update(give_up_at=timezone.now() - timedelta(seconds=1))
        self.attempt(503)
        self.assertEqual(self.delivery.state, 'failed')

        response = self.as_user(self.manager).post(f'/api/v2/ledger/webhook-deliveries/{self.delivery.id}/retry/')
        self.assertEqual(response.status_code, 200)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.state, 'pending')
        self.assertTrue(self.delivery.give_up_at > timezone.now() + timedelta(days=2, hours=23))
        self.attempt(200)
        self.assertEqual(self.delivery.state, 'delivered')

    def test_only_staff_of_the_gym_can_retry(self):
        for user in (self.member, self.outsider_manager):
            response = self.as_user(user).post(f'/api/v2/ledger/webhook-deliveries/{self.delivery.id}/retry/')
            self.assertIn(response.status_code, (403, 404))

    def test_a_target_that_turns_private_later_is_not_called(self):
        private = [(2, 1, 6, '', ('10.0.0.9', 443))]
        with mock.patch('wger.companion_ledger.webhooks.socket.getaddrinfo', return_value=private), mock.patch(
            'wger.companion_ledger.webhooks.requests.post'
        ) as post:
            webhooks.attempt(self.delivery.pk)
        post.assert_not_called()
        self.delivery.refresh_from_db()
        self.assertEqual((self.delivery.state, self.delivery.last_error), ('pending', 'url_private'))

    def test_a_disabled_webhook_fails_its_waiting_delivery(self):
        TicketWebhook.objects.update(enabled=False)
        self.attempt()
        self.assertEqual((self.delivery.state, self.delivery.last_error), ('failed', 'webhook_disabled'))

    def test_a_row_being_delivered_is_not_taken_twice(self):
        WebhookDelivery.objects.filter(pk=self.delivery.pk).update(next_attempt_at=timezone.now() + timedelta(minutes=1))
        done, calls = self.attempt()
        self.assertIsNone(done)
        self.assertEqual(calls, [])

    def test_the_sweep_delivers_everything_due(self):
        with public_dns(), mock.patch('wger.companion_ledger.webhooks.requests.post', return_value=reply(200)):
            delivered = webhooks.deliver_due()
        self.assertEqual(len(delivered), 1)
        self.delivery.refresh_from_db()
        self.assertEqual(self.delivery.state, 'delivered')

    def test_the_owner_sees_recent_deliveries_with_their_state(self):
        self.attempt(500)
        data = self.as_user(self.manager).get(self.url()).data
        self.assertEqual(data['deliveries'][0]['state'], 'pending')
        self.assertEqual(data['deliveries'][0]['last_status'], 500)
