# -*- coding: utf-8 -*-

# wger-companion S-141 - the Web Push crypto against the RFC 8291 test vector, plus preferences, quiet hours, the gym
# switch and the ticket-redeemed trigger.
import json
import os
from datetime import datetime, timezone as dt_timezone
from unittest import mock

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth.models import Permission, User
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language
from wger.gym.models import Gym

from . import service, webpush
from .models import PushGymSwitch, PushPreference, PushSubscription

# RFC 8291 section 5 / appendix A.
RFC = {
    'plaintext': b'When I grow up, I want to be a watermelon',
    'as_private': 'yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw',
    'ua_public': 'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4',
    'auth': 'BTBZMqHH6r4Tts7J_aSIgg',
    'salt': 'DGv6ra1nlYgDCS1FRnbzlw',
    'encrypted': 'DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN',
}


class WebPushCryptoTestCase(APITestCase):
    def test_encrypt_matches_the_rfc_8291_vector(self):
        private = ec.derive_private_key(int.from_bytes(webpush.b64u_decode(RFC['as_private']), 'big'), ec.SECP256R1())
        body = webpush.encrypt(RFC['plaintext'], RFC['ua_public'], RFC['auth'], ephemeral=private, salt=webpush.b64u_decode(RFC['salt']))
        self.assertEqual(webpush.b64u_encode(body), RFC['encrypted'])

    def test_vapid_authorization_is_a_verifiable_es256_token_for_the_push_service_origin(self):
        keys = webpush.generate_vapid_keys()
        header = webpush.vapid_authorization('https://push.example.com/send/abc', keys['private'], 'mailto:a@b.c', now=1_000_000)
        token = header.split('t=')[1].split(',')[0]
        self.assertTrue(header.endswith(f"k={keys['public']}"))
        public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.b64u_decode(keys['public']))
        claims = jwt.decode(token, public, algorithms=['ES256'], audience='https://push.example.com', options={'verify_exp': False})
        self.assertEqual(claims['sub'], 'mailto:a@b.c')
        self.assertEqual(claims['exp'], 1_000_000 + webpush.VAPID_TTL_SECONDS)


class PushApiTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.keys = webpush.generate_vapid_keys()
        patcher = mock.patch.dict(os.environ, {'COMPANION_VAPID_PRIVATE_KEY': self.keys['private']})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.alice = User.objects.create_user('alice', password='x')
        self.bob = User.objects.create_user('bob', password='x')
        ua = ec.generate_private_key(ec.SECP256R1())
        from cryptography.hazmat.primitives import serialization

        self.ua_public = webpush.b64u_encode(ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
        self.auth = webpush.b64u_encode(os.urandom(16))

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def subscribe(self, user, endpoint='https://push.example.com/send/1'):
        return self.client_for(user).post(
            '/api/v2/companion/push/subscription/', {'endpoint': endpoint, 'keys': {'p256dh': self.ua_public, 'auth': self.auth}}, format='json'
        )

    def test_requires_authentication(self):
        self.assertIn(APIClient().get('/api/v2/companion/push/').status_code, (401, 403))

    def test_config_exposes_the_public_key_and_defaults_every_kind_on(self):
        data = self.client_for(self.alice).get('/api/v2/companion/push/').json()
        self.assertEqual(data['public_key'], self.keys['public'])
        self.assertTrue(data['enabled'])
        self.assertEqual(data['kinds'], {'routine_changed': True, 'ticket_redeemed': True, 'streak_risk': True, 'session_forgotten': True, 'session_comment': True})
        self.assertEqual(data['devices'], 0)

    def test_disabled_without_a_vapid_key(self):
        with mock.patch.dict(os.environ, {'COMPANION_VAPID_PRIVATE_KEY': ''}):
            data = self.client_for(self.alice).get('/api/v2/companion/push/').json()
        self.assertFalse(data['enabled'])
        self.assertIsNone(data['public_key'])

    def test_subscribe_is_idempotent_and_moves_a_device_between_accounts(self):
        self.assertEqual(self.subscribe(self.alice).status_code, 201)
        self.subscribe(self.alice)
        self.assertEqual(PushSubscription.objects.count(), 1)
        self.subscribe(self.bob)
        self.assertEqual(PushSubscription.objects.get().user, self.bob)

    def test_rejects_a_plain_http_endpoint_and_missing_keys(self):
        self.assertEqual(self.client_for(self.alice).post('/api/v2/companion/push/subscription/', {'endpoint': 'http://x', 'keys': {}}, format='json').status_code, 400)
        self.assertEqual(self.client_for(self.alice).post('/api/v2/companion/push/subscription/', {'endpoint': 'https://x.test/1'}, format='json').status_code, 400)

    def test_unsubscribe_only_removes_the_callers_device(self):
        self.subscribe(self.alice)
        self.client_for(self.bob).delete('/api/v2/companion/push/subscription/', {'endpoint': 'https://push.example.com/send/1'}, format='json')
        self.assertEqual(PushSubscription.objects.count(), 1)
        self.client_for(self.alice).delete('/api/v2/companion/push/subscription/', {'endpoint': 'https://push.example.com/send/1'}, format='json')
        self.assertEqual(PushSubscription.objects.count(), 0)

    def test_preferences_validate_and_merge(self):
        client = self.client_for(self.alice)
        data = client.put('/api/v2/companion/push/preferences/', {'kinds': {'streak_risk': False, 'session_forgotten': True}, 'quiet_start': 22, 'quiet_end': 7}, format='json').json()
        self.assertEqual(data['kinds'], {'routine_changed': True, 'ticket_redeemed': True, 'streak_risk': False, 'session_forgotten': True, 'session_comment': True})
        self.assertEqual((data['quiet_start'], data['quiet_end']), (22, 7))
        self.assertEqual(client.put('/api/v2/companion/push/preferences/', {'kinds': {'nope': True}}, format='json').status_code, 400)
        self.assertEqual(client.put('/api/v2/companion/push/preferences/', {'quiet_start': 24}, format='json').status_code, 400)

    def test_quiet_hours_wrap_midnight(self):
        pref = PushPreference(user=self.alice, quiet_start=22, quiet_end=7)
        at = lambda hour: datetime(2026, 1, 1, hour, 30, tzinfo=dt_timezone.utc)  # noqa: E731
        with self.settings(TIME_ZONE='UTC'):
            self.assertTrue(service.in_quiet_hours(pref, self.alice, at(23)))
            self.assertTrue(service.in_quiet_hours(pref, self.alice, at(3)))
            self.assertFalse(service.in_quiet_hours(pref, self.alice, at(12)))
            self.assertFalse(service.in_quiet_hours(PushPreference(user=self.alice), self.alice, at(23)))

    def test_notify_sends_encrypted_to_each_device_and_prunes_gone_ones(self):
        self.subscribe(self.alice, 'https://push.example.com/send/live')
        self.subscribe(self.alice, 'https://push.example.com/send/gone')

        def fake_post(url, data, headers, timeout):
            return mock.Mock(status_code=410 if url.endswith('gone') else 201)

        with mock.patch('wger.companion_push.webpush.requests.post', side_effect=fake_post) as post:
            sent = service.notify(self.alice, 'ticket_redeemed', 'Title', 'Body', '/go/store')
        self.assertEqual(sent, 1)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(list(PushSubscription.objects.values_list('endpoint', flat=True)), ['https://push.example.com/send/live'])
        headers = post.call_args_list[0].kwargs['headers']
        self.assertEqual(headers['Content-Encoding'], 'aes128gcm')
        self.assertTrue(headers['Authorization'].startswith('vapid t='))

    def test_notify_respects_switches_quiet_hours_and_the_gym(self):
        self.subscribe(self.alice)
        with mock.patch('wger.companion_push.webpush.requests.post', return_value=mock.Mock(status_code=201)) as post:
            self.client_for(self.alice).put('/api/v2/companion/push/preferences/', {'kinds': {'ticket_redeemed': False}}, format='json')
            self.assertEqual(service.notify(self.alice, 'ticket_redeemed', 't', 'b'), 0)
            self.assertEqual(service.notify(self.alice, 'streak_risk', 't', 'b'), 1)
            with mock.patch.object(service, 'in_quiet_hours', return_value=True):
                self.assertEqual(service.notify(self.alice, 'streak_risk', 't', 'b'), 0)
            profile = self.alice.userprofile
            profile.gym_id = None
            with mock.patch.object(service, 'gym_allows', return_value=False):
                self.assertEqual(service.notify(self.alice, 'streak_risk', 't', 'b'), 0)
            self.assertEqual(post.call_count, 1)

    def test_test_endpoint_ignores_switches_but_not_a_missing_key(self):
        self.subscribe(self.alice)
        self.client_for(self.alice).put('/api/v2/companion/push/preferences/', {'kinds': {'ticket_redeemed': False, 'streak_risk': False, 'routine_changed': False}}, format='json')
        with mock.patch('wger.companion_push.webpush.requests.post', return_value=mock.Mock(status_code=201)):
            self.assertEqual(self.client_for(self.alice).post('/api/v2/companion/push/test/', {'title': 'Hi'}, format='json').json(), {'sent': 1})
        with mock.patch.dict(os.environ, {'COMPANION_VAPID_PRIVATE_KEY': ''}):
            self.assertEqual(self.client_for(self.alice).post('/api/v2/companion/push/test/', {}, format='json').json(), {'sent': 0})

    def test_gym_switch_is_for_managers_only(self):
        self.assertEqual(self.client_for(self.alice).get('/api/v2/companion/push/gym/').status_code, 403)
        manager = User.objects.create_user('mgr', password='x')
        manager.user_permissions.add(Permission.objects.get(codename='manage_gym'))
        manager = User.objects.get(pk=manager.pk)
        gym = Gym.objects.create(name='Test gym')
        manager.userprofile.gym = gym
        manager.userprofile.save()
        manager = User.objects.get(pk=manager.pk)
        client = self.client_for(manager)
        self.assertEqual(client.get('/api/v2/companion/push/gym/').json(), {'enabled': True})
        self.assertEqual(client.put('/api/v2/companion/push/gym/', {'enabled': False}, format='json').json(), {'enabled': False})
        self.assertFalse(PushGymSwitch.objects.get(gym_id=gym.id).enabled)
        self.assertEqual(client.put('/api/v2/companion/push/gym/', {'enabled': 'no'}, format='json').status_code, 400)
