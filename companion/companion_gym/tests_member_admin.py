# -*- coding: utf-8 -*-

# S-150 - member accounts from the roster: scoping, role limits, one-time links, deactivation, audit.
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone

from wger.manager.models import WorkoutSession

from .models import MemberAuditEntry, MemberInvite
from .tests import GymConfigApiTestCase, _user

BASE = '/api/v2/trainer/members/'


class MemberAdminTestCase(GymConfigApiTestCase):
    def create(self, user, **body):
        return self.as_user(user).post(f'{BASE}create/', {'username': 'newbie', **body}, format='json')

    def test_a_trainer_creates_a_member_in_their_own_gym_with_a_one_time_link(self):
        res = self.create(self.trainer, first_name='Nia', last_name='Lev', email='nia@example.com')
        assert res.status_code == 201
        user = User.objects.get(username='newbie')
        assert user.userprofile.gym_id == self.gym.id
        assert not user.has_usable_password()
        assert res.data['invite_token'] and res.data['member']['full_name'] == 'Nia Lev'
        assert MemberAuditEntry.objects.get().action == 'create'

    def test_members_cannot_create_and_bad_input_is_rejected(self):
        assert self.create(self.member).status_code == 403
        assert self.create(self.trainer, username='member').status_code == 400
        assert self.create(self.trainer, username='').status_code == 400
        assert self.create(self.trainer, email='nope').status_code == 400

    def test_accepting_the_link_sets_the_password_once(self):
        token = self.create(self.trainer).data['invite_token']
        accept = self.as_user(self.member).post
        assert accept('/api/v2/auth/invite/accept/', {'token': token, 'password': '123'}, format='json').status_code == 400
        ok = accept('/api/v2/auth/invite/accept/', {'token': token, 'password': 'Correct-horse-9'}, format='json')
        assert ok.status_code == 200
        assert User.objects.get(username='newbie').check_password('Correct-horse-9')
        again = accept('/api/v2/auth/invite/accept/', {'token': token, 'password': 'Another-pass-9'}, format='json')
        assert again.status_code == 404

    def test_expired_and_unknown_links_answer_the_same(self):
        token = self.create(self.trainer).data['invite_token']
        MemberInvite.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        for t in (token, 'nonsense'):
            res = self.as_user(self.member).post('/api/v2/auth/invite/accept/', {'token': t, 'password': 'Correct-horse-9'}, format='json')
            assert res.status_code == 404

    def test_a_new_reset_link_replaces_the_old_one(self):
        old = self.create(self.trainer).data['invite_token']
        member_id = User.objects.get(username='newbie').id
        new = self.as_user(self.trainer).post(f'{BASE}{member_id}/reset-link/').data['invite_token']
        client = self.as_user(self.member)
        assert client.post('/api/v2/auth/invite/accept/', {'token': old, 'password': 'Correct-horse-9'}, format='json').status_code == 404
        assert client.post('/api/v2/auth/invite/accept/', {'token': new, 'password': 'Correct-horse-9'}, format='json').status_code == 200

    def test_trainers_reach_only_plain_members_of_their_gym(self):
        other = _user('stranger', self.other_gym)
        for target in (other, self.manager, self.trainer):
            assert self.as_user(self.trainer).get(f'{BASE}{target.id}/').status_code == 404
        assert self.as_user(self.trainer).get(f'{BASE}{self.member.id}/').status_code == 200
        assert self.as_user(self.manager).get(f'{BASE}{self.trainer.id}/').status_code == 200
        assert self.as_user(self.member).get(f'{BASE}{self.member.id}/').status_code == 404

    def test_edit_changes_only_given_fields_and_is_audited(self):
        res = self.as_user(self.trainer).patch(f'{BASE}{self.member.id}/', {'first_name': 'Dana', 'email': 'd@x.com'}, format='json')
        assert res.status_code == 200 and res.data['first_name'] == 'Dana'
        self.member.refresh_from_db()
        assert self.member.username == 'member' and self.member.email == 'd@x.com'
        assert MemberAuditEntry.objects.get().detail == 'first_name, email'
        bad = self.as_user(self.trainer).patch(f'{BASE}{self.member.id}/', {'email': 'nope'}, format='json')
        assert bad.status_code == 400

    def test_deactivate_blocks_login_and_reactivate_restores_it(self):
        client = self.as_user(self.trainer)
        off = client.post(f'{BASE}{self.member.id}/active/', {'active': False}, format='json')
        assert off.data['is_active'] is False
        self.member.refresh_from_db()
        assert not self.member.is_active
        client.post(f'{BASE}{self.member.id}/active/', {'active': True}, format='json')
        self.member.refresh_from_db()
        assert self.member.is_active
        assert list(MemberAuditEntry.objects.values_list('action', flat=True).order_by('id')) == ['deactivate', 'reactivate']

    def test_hard_delete_is_manager_only_and_needs_the_typed_username(self):
        url = f'{BASE}{self.member.id}/'
        assert self.as_user(self.trainer).delete(url, {'confirm_username': 'member'}, format='json').status_code == 403
        manager = self.as_user(self.manager)
        assert manager.delete(url, {'confirm_username': 'wrong'}, format='json').status_code == 400
        assert manager.delete(url, {'confirm_username': 'member'}, format='json').status_code == 204
        assert not User.objects.filter(username='member').exists()
        assert MemberAuditEntry.objects.get().target_username == 'member'

    def test_audit_log_is_for_managers_of_the_gym(self):
        self.create(self.trainer)
        assert self.as_user(self.trainer).get(f'{BASE}audit/').status_code == 403
        assert self.as_user(self.outsider_manager).get(f'{BASE}audit/').data == []
        rows = self.as_user(self.manager).get(f'{BASE}audit/').data
        assert [(r['actor'], r['target'], r['action']) for r in rows] == [('trainer', 'newbie', 'create')]

    def test_overview_summarises_finished_sessions(self):
        now = timezone.now()
        WorkoutSession.objects.create(user=self.member, datetime_start=now - timedelta(hours=2), datetime_end=now - timedelta(hours=1))
        WorkoutSession.objects.create(user=self.member, datetime_start=now - timedelta(days=1))
        data = self.as_user(self.trainer).get(f'{BASE}{self.member.id}/overview/').data
        assert data['totals']['sessions'] == 1 and data['totals']['last_30_days'] == 1
        assert len(data['sessions']) == 2
        assert self.as_user(self.trainer).get(f'{BASE}{self.outsider_manager.id}/overview/').status_code == 404
