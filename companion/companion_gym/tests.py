# -*- coding: utf-8 -*-

# wger-companion S-56/S-57 - role gating and gym scoping of the gym-config endpoints.
from django.contrib.auth.models import Permission, User
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language
from wger.gym.models import Gym

from .models import GymCheckInItem, GymTicketDefinition


def _user(name, gym, *codenames):
    user = User.objects.create_user(name, password='x')
    user.userprofile.gym = gym
    user.userprofile.save()
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return user


class GymConfigApiTestCase(APITestCase):
    def setUp(self):
        # UserProfile.notification_language defaults to language 2; the test DB has no fixtures.
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.gym = Gym.objects.create(name='Home gym')
        self.other_gym = Gym.objects.create(name='Other gym')
        self.manager = _user('manager', self.gym, 'manage_gym')
        self.trainer = _user('trainer', self.gym, 'gym_trainer')
        self.member = _user('member', self.gym)
        self.outsider_manager = _user('outsider', self.other_gym, 'manage_gym')

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client


class GymRoleTestCase(GymConfigApiTestCase):
    def test_role_reflects_permissions(self):
        for user, expected in [
            (self.manager, {'is_trainer': True, 'is_manager': True}),
            (self.trainer, {'is_trainer': True, 'is_manager': False}),
            (self.member, {'is_trainer': False, 'is_manager': False}),
        ]:
            self.assertEqual(self.as_user(user).get('/api/v2/gym/role/').json(), expected)


class CheckInItemActiveTestCase(GymConfigApiTestCase):
    def test_items_default_active_and_can_be_deactivated_by_a_manager_only(self):
        created = self.as_user(self.manager).post(
            '/api/v2/gym/checkin-items/', {'kind': 'daily', 'name': 'Sleep', 'value_type': 'number'}, format='json'
        )
        self.assertEqual(created.status_code, 200)
        self.assertTrue(created.json()['active'])

        url = f'/api/v2/gym/checkin-items/{created.json()["id"]}/'
        self.assertEqual(self.as_user(self.trainer).patch(url, {'active': False}, format='json').status_code, 403)
        patched = self.as_user(self.manager).patch(url, {'active': False}, format='json')
        self.assertEqual(patched.status_code, 200)
        self.assertFalse(patched.json()['active'])
        self.assertFalse(GymCheckInItem.objects.get().active)

    def test_inactive_items_are_still_listed_so_the_client_can_show_them_to_managers(self):
        GymCheckInItem.objects.create(gym=self.gym, kind='daily', name='Sleep', value_type='number', active=False)
        listed = self.as_user(self.member).get('/api/v2/gym/checkin-items/').json()
        self.assertIn(('Sleep', False), [(i['name'], i['active']) for i in listed if not i['is_default']])


class DefaultCheckInItemsTestCase(GymConfigApiTestCase):
    url = '/api/v2/gym/checkin-items/'

    def listed(self, user):
        return self.as_user(user).get(self.url).json()

    def default(self, user, key):
        return next(i for i in self.listed(user) if i['default_key'] == key)

    def test_every_role_sees_the_defaults_and_seeding_is_idempotent(self):
        for user in (self.member, self.trainer, self.manager, self.member):
            keys = sorted(i['default_key'] for i in self.listed(user) if i['is_default'])
            self.assertEqual(keys, ['body_measurements', 'sleep', 'weight'])
        self.assertEqual(GymCheckInItem.objects.filter(gym=self.gym).count(), 3)

    def test_seeding_keeps_existing_custom_items_and_is_per_gym(self):
        GymCheckInItem.objects.create(gym=self.gym, kind='pre', name='Energy', value_type='scale_1_5')
        self.listed(self.manager)
        self.assertEqual(GymCheckInItem.objects.filter(gym=self.gym).count(), 4)
        self.assertEqual(GymCheckInItem.objects.filter(gym=self.other_gym).count(), 0)

        weight = self.default(self.manager, 'weight')
        self.as_user(self.manager).patch(f'{self.url}{weight["id"]}/', {'name': 'Body weight'}, format='json')
        self.assertEqual(self.default(self.outsider_manager, 'weight')['name'], 'Weight')

    def test_manager_edits_a_default_but_not_its_schedule_and_others_cannot(self):
        weight = self.default(self.member, 'weight')
        detail = f'{self.url}{weight["id"]}/'
        self.assertEqual(self.as_user(self.trainer).patch(detail, {'name': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.as_user(self.manager).patch(detail, {'kind': 'pre'}, format='json').status_code, 400)
        patched = self.as_user(self.manager).patch(detail, {'name': 'Body weight', 'unit': 'lb'}, format='json').json()
        self.assertEqual((patched['name'], patched['unit'], patched['modified'], patched['metric']), ('Body weight', 'lb', True, 'weight'))
        self.assertEqual(self.default(self.member, 'weight')['name'], 'Body weight')

    def test_deleting_a_default_deactivates_it_and_restore_brings_it_back(self):
        sleep = self.default(self.manager, 'sleep')
        detail = f'{self.url}{sleep["id"]}/'
        self.as_user(self.manager).patch(detail, {'name': 'Rest'}, format='json')
        deleted = self.as_user(self.manager).delete(detail)
        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(deleted.json()['active'])
        self.assertFalse(self.default(self.member, 'sleep')['active'])

        self.assertEqual(self.as_user(self.member).post(f'{detail}restore/').status_code, 403)
        restored = self.as_user(self.manager).post(f'{detail}restore/').json()
        self.assertEqual((restored['name'], restored['active'], restored['modified']), ('Sleep Hours', True, False))
        self.assertEqual(restored['id'], sleep['id'])

    def test_restore_is_for_defaults_only_and_opt_outs_survive_edits(self):
        custom = self.as_user(self.manager).post(self.url, {'kind': 'daily', 'name': 'Mood', 'value_type': 'number'}, format='json').json()
        self.assertEqual(self.as_user(self.manager).post(f'{self.url}{custom["id"]}/restore/').status_code, 400)

        body = self.default(self.member, 'body_measurements')
        self.as_user(self.member).post(f'{self.url}{body["id"]}/opt-out/', {'opted_out': True}, format='json')
        self.as_user(self.manager).patch(f'{self.url}{body["id"]}/', {'active': False}, format='json')
        self.as_user(self.manager).post(f'{self.url}{body["id"]}/restore/')
        self.assertTrue(self.default(self.member, 'body_measurements')['opted_out'])

    def test_prompt_set_is_the_effective_set(self):
        self.as_user(self.manager).post(self.url, {'kind': 'pre', 'name': 'Energy', 'value_type': 'scale_1_5'}, format='json')
        self.as_user(self.manager).delete(f'{self.url}{self.default(self.manager, "weight")["id"]}/')
        effective = [(i['default_key'] or i['name']) for i in self.listed(self.member) if i['active']]
        self.assertEqual(sorted(effective), ['Energy', 'body_measurements', 'sleep'])


class TicketDefinitionTestCase(GymConfigApiTestCase):
    url = '/api/v2/gym/ticket-definitions/'

    def create(self, user, **overrides):
        return self.as_user(user).post(self.url, {'name': 'PT session', 'price_copper': 5000, **overrides}, format='json')

    def test_manager_and_trainer_can_create_member_cannot(self):
        self.assertEqual(self.create(self.manager).status_code, 201)
        self.assertEqual(self.create(self.trainer, name='Form check').status_code, 201)
        self.assertEqual(self.create(self.member).status_code, 403)
        self.assertEqual(GymTicketDefinition.objects.filter(gym=self.gym).count(), 2)

    def test_price_must_be_positive(self):
        self.assertEqual(self.create(self.manager, price_copper=0).status_code, 400)
        self.assertEqual(self.create(self.manager, price_copper=-5).status_code, 400)
        self.assertEqual(self.create(self.manager, name='').status_code, 400)

    def test_members_see_only_enabled_definitions_staff_see_all(self):
        GymTicketDefinition.objects.create(gym=self.gym, name='On', price_copper=100)
        GymTicketDefinition.objects.create(gym=self.gym, name='Off', price_copper=100, enabled=False)
        names = lambda user: sorted(d['name'] for d in self.as_user(user).get(self.url).json())
        self.assertEqual(names(self.member), ['On'])
        self.assertEqual(names(self.trainer), ['Off', 'On'])
        self.assertEqual(names(self.manager), ['Off', 'On'])

    def test_definitions_are_gym_scoped(self):
        definition = GymTicketDefinition.objects.create(gym=self.gym, name='Mine', price_copper=100)
        detail = f'{self.url}{definition.id}/'
        self.assertEqual(self.as_user(self.outsider_manager).get(self.url).json(), [])
        self.assertEqual(self.as_user(self.outsider_manager).patch(detail, {'name': 'x'}, format='json').status_code, 404)
        self.assertEqual(self.as_user(self.outsider_manager).delete(detail).status_code, 404)
        self.assertEqual(GymTicketDefinition.objects.get().name, 'Mine')

    def test_edit_disable_and_delete(self):
        definition = GymTicketDefinition.objects.create(gym=self.gym, name='Old', price_copper=100)
        detail = f'{self.url}{definition.id}/'
        self.assertEqual(self.as_user(self.member).patch(detail, {'name': 'x'}, format='json').status_code, 403)
        self.assertEqual(self.as_user(self.member).delete(detail).status_code, 403)

        patched = self.as_user(self.trainer).patch(
            detail, {'name': 'New', 'description': 'One hour', 'price_copper': 250, 'enabled': False}, format='json'
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(
            patched.json(),
            {'id': str(definition.id), 'name': 'New', 'description': 'One hour', 'price_copper': 250, 'enabled': False},
        )
        self.assertEqual(self.as_user(self.manager).delete(detail).status_code, 204)
        self.assertFalse(GymTicketDefinition.objects.exists())
