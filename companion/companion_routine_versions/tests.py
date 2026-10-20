# -*- coding: utf-8 -*-

# wger-companion S-63 - checksum idempotency, author attribution, coalescing, per-user isolation, owner/trainer access.
from datetime import timedelta

from django.contrib.auth.models import Permission, User
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language
from wger.gym.models import Gym
from wger.manager.models import Routine

from .models import RoutineVersion

URL = '/api/v2/companion/routine-versions/'


def _user(name, gym=None, *codenames):
    user = User.objects.create_user(name, password='x')
    if gym:
        user.userprofile.gym = gym
        user.userprofile.save()
    user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return user


def _routine(user):
    return Routine.objects.create(user=user, name='R', start='2026-01-01', end='2026-02-01')


def _body(routine, n, **extra):
    return {'routine': routine.id, 'kind': 'apply', 'yaml': f'schema: 1\nn: {n}\n', 'checksum': f'{n:016x}', **extra}


class Base(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.gym = Gym.objects.create(name='Home gym')
        self.other_gym = Gym.objects.create(name='Other gym')
        self.alice = _user('alice', self.gym)
        self.bob = _user('bob', self.gym)
        self.trainer = _user('trainer', self.gym, 'gym_trainer')
        self.outside_trainer = _user('outside', self.other_gym, 'gym_trainer')
        self.routine = _routine(self.alice)

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def post(self, user, body):
        return self.as_user(user).post(URL, body, format='json')

    def history(self, caller, routine=None, **params):
        return self.as_user(caller).get(URL, {'routine': (routine or self.routine).id, **params}).json()['results']

class RoutineVersionsTestCase(Base):
    def test_requires_authentication(self):
        self.assertIn(APIClient().get(URL, {'routine': 1}).status_code, (401, 403))

    def test_creates_numbered_versions_chained_by_parent(self):
        first = self.post(self.alice, _body(self.routine, 1))
        second = self.post(self.alice, _body(self.routine, 2, message='heavier', tag='v2'))
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        rows = self.history(self.alice)
        self.assertEqual([r['number'] for r in rows], [2, 1])
        self.assertEqual(rows[0]['parent'], rows[1]['id'])
        self.assertEqual((rows[0]['message'], rows[0]['tag']), ('heavier', 'v2'))
        self.assertNotIn('yaml', rows[0])

    def test_same_checksum_as_latest_creates_nothing(self):
        self.post(self.alice, _body(self.routine, 1))
        again = self.post(self.alice, _body(self.routine, 1))
        self.assertEqual((again.status_code, again.json()['created']), (200, False))
        self.assertEqual(len(self.history(self.alice)), 1)

    def test_returning_to_an_older_checksum_is_a_new_version(self):
        for n in (1, 2, 1):
            self.post(self.alice, _body(self.routine, n))
        self.assertEqual([r['checksum'] for r in self.history(self.alice)], [f'{1:016x}', f'{2:016x}', f'{1:016x}'])

    def test_baseline_is_skipped_once_any_version_exists(self):
        self.assertEqual(self.post(self.alice, _body(self.routine, 1, kind='baseline')).status_code, 201)
        self.assertEqual(self.post(self.alice, _body(self.routine, 2, kind='baseline')).json()['created'], False)
        self.assertEqual(len(self.history(self.alice)), 1)

    def test_detail_returns_the_yaml_and_patch_annotates(self):
        version = self.post(self.alice, _body(self.routine, 1)).json()['version']
        client = self.as_user(self.alice)
        self.assertEqual(client.get(f'{URL}{version["id"]}/').json()['yaml'], 'schema: 1\nn: 1\n')
        patched = client.patch(f'{URL}{version["id"]}/', {'message': 'keeper', 'tag': 'good'}, format='json').json()
        self.assertEqual((patched['message'], patched['tag']), ('keeper', 'good'))
        self.assertEqual(client.patch(f'{URL}{version["id"]}/', {'tag': 'x' * 41}, format='json').status_code, 400)

    def test_validation(self):
        for patch in ({'kind': 'nope'}, {'yaml': ' '}, {'checksum': 'xyz'}, {'message': 'm' * 201}):
            self.assertEqual(self.post(self.alice, {**_body(self.routine, 1), **patch}).status_code, 400, patch)
        self.assertEqual(self.post(self.alice, {**_body(self.routine, 1), 'yaml': 'x' * (256 * 1024 + 1)}).status_code, 400)

    def test_restored_from_must_be_the_same_routine_history(self):
        other = self.post(self.alice, _body(_routine(self.alice), 5)).json()['version']
        self.assertEqual(self.post(self.alice, _body(self.routine, 1, restored_from=other['id'])).status_code, 400)
        mine = self.post(self.alice, _body(self.routine, 1)).json()['version']
        restored = self.post(self.alice, _body(self.routine, 2, kind='restore', restored_from=mine['id'])).json()['version']
        self.assertEqual(restored['restored_from'], mine['id'])

    def test_users_are_isolated(self):
        self.post(self.alice, _body(self.routine, 1))
        self.assertEqual(self.history(self.bob), [])
        self.assertEqual(self.post(self.bob, _body(self.routine, 2)).status_code, 404)
        version = RoutineVersion.objects.get()
        self.assertEqual(self.as_user(self.bob).get(f'{URL}{version.id}/').status_code, 404)
        self.assertEqual(self.as_user(self.bob).patch(f'{URL}{version.id}/', {'tag': 'x'}, format='json').status_code, 404)
        self.assertEqual(self.as_user(self.bob).get(URL, {'routine': self.routine.id, 'user': self.alice.id}).status_code, 404)

    def test_each_users_history_numbers_independently(self):
        bobs = _routine(self.bob)
        self.post(self.alice, _body(self.routine, 1))
        self.assertEqual(self.post(self.bob, _body(bobs, 1)).json()['version']['number'], 1)

    def test_author_is_the_caller_with_a_readable_name(self):
        self.alice.first_name, self.alice.last_name = 'Alice', 'Lee'
        self.alice.save()
        version = self.post(self.alice, _body(self.routine, 1)).json()['version']
        self.assertEqual((version['author_id'], version['author_name']), (self.alice.id, 'Alice Lee'))

    def test_trainer_edit_through_the_members_login_is_attributed_to_the_trainer(self):
        version = self.post(self.alice, _body(self.routine, 1, author_username='trainer')).json()['version']
        self.assertEqual((version['author_id'], version['author_name']), (self.trainer.id, 'trainer'))

    def test_a_non_coach_cannot_be_named_as_author(self):
        for name in ('bob', 'outside'):
            self.assertEqual(self.post(self.alice, _body(self.routine, 1, author_username=name)).status_code, 403, name)
        self.assertEqual(self.post(self.alice, _body(self.routine, 1, author_username='ghost')).status_code, 403)

    def test_trainer_reads_and_writes_a_gym_members_history_with_own_token(self):
        self.post(self.alice, _body(self.routine, 1))
        self.assertEqual(len(self.history(self.trainer, user=self.alice.id)), 1)
        written = self.post(self.trainer, _body(self.routine, 2, user=self.alice.id)).json()['version']
        self.assertEqual(written['author_id'], self.trainer.id)
        self.assertEqual(RoutineVersion.objects.get(pk=written['id']).user_id, self.alice.id)

    def test_trainer_outside_the_gym_or_a_plain_member_gets_404(self):
        self.post(self.alice, _body(self.routine, 1))
        for who in (self.outside_trainer, self.bob):
            self.assertEqual(self.as_user(who).get(URL, {'routine': self.routine.id, 'user': self.alice.id}).status_code, 404)
            self.assertEqual(self.post(who, _body(self.routine, 2, user=self.alice.id)).status_code, 404)
        self.assertEqual(self.as_user(self.outside_trainer).get(f'{URL}{RoutineVersion.objects.get().id}/').status_code, 404)

    def test_a_trainer_cannot_reach_another_staff_account(self):
        manager = _user('manager', self.gym, 'manage_gym')
        self.assertEqual(self.as_user(self.trainer).get(URL, {'routine': 1, 'user': manager.id}).status_code, 404)


class CoalescingTestCase(Base):
    def edit(self, user, n, **extra):
        return self.post(user, _body(self.routine, n, kind='edit', coalesce=True, **extra))

    def test_rapid_edits_by_one_author_amend_a_single_version(self):
        self.post(self.alice, _body(self.routine, 1, kind='baseline'))
        created = self.edit(self.alice, 2)
        amended = self.edit(self.alice, 3)
        self.assertEqual((created.json()['created'], amended.json()['created'], amended.json()['amended']), (True, False, True))
        rows = self.history(self.alice)
        self.assertEqual([r['number'] for r in rows], [2, 1])
        self.assertEqual(rows[0]['checksum'], f'{3:016x}')
        self.assertEqual(RoutineVersion.objects.get(number=2).yaml, 'schema: 1\nn: 3\n')

    def test_editing_back_to_the_parents_content_removes_the_amended_version(self):
        self.post(self.alice, _body(self.routine, 1, kind='baseline'))
        self.edit(self.alice, 2)
        back = self.edit(self.alice, 1)
        self.assertEqual(back.json()['version']['number'], 1)
        self.assertEqual(len(self.history(self.alice)), 1)

    def test_the_window_closes_after_ten_minutes(self):
        self.post(self.alice, _body(self.routine, 1, kind='baseline'))
        self.edit(self.alice, 2)
        RoutineVersion.objects.filter(number=2).update(updated_at=timezone.now() - timedelta(hours=2, minutes=1))
        self.assertEqual(self.edit(self.alice, 3).json()['created'], True)
        self.assertEqual(len(self.history(self.alice)), 3)

    def test_a_different_author_starts_a_new_version(self):
        self.post(self.alice, _body(self.routine, 1, kind='baseline'))
        self.edit(self.alice, 2)
        self.assertEqual(self.edit(self.alice, 3, author_username='trainer').json()['created'], True)

    def test_a_message_or_tag_closes_the_run(self):
        self.post(self.alice, _body(self.routine, 1, kind='baseline'))
        version = self.edit(self.alice, 2).json()['version']
        self.as_user(self.alice).patch(f'{URL}{version["id"]}/', {'tag': 'keep'}, format='json')
        self.assertEqual(self.edit(self.alice, 3).json()['created'], True)

    def test_apply_and_restore_never_coalesce(self):
        self.post(self.alice, _body(self.routine, 1, kind='baseline'))
        self.edit(self.alice, 2)
        self.assertEqual(self.post(self.alice, _body(self.routine, 3, kind='apply', coalesce=True)).json()['created'], True)
        self.assertEqual(self.edit(self.alice, 4).json()['created'], True)

    def test_coalescing_needs_the_flag(self):
        self.post(self.alice, _body(self.routine, 1, kind='baseline'))
        self.post(self.alice, _body(self.routine, 2, kind='edit'))
        self.assertEqual(self.post(self.alice, _body(self.routine, 3, kind='edit')).json()['created'], True)
