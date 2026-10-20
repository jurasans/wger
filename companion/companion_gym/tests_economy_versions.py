# -*- coding: utf-8 -*-

# S-137 - economy drafts, publishing and the recompute button.
from datetime import timedelta

from django.utils import timezone

from wger.companion_ledger.models import EarnedSession
from wger.manager.models import WorkoutLog, WorkoutSession

from .models import GymEconomyOverride, GymEconomyVersion
from .tests import GymConfigApiTestCase

URL = '/api/v2/gym/economy-versions/'


class EconomyVersionsTestCase(GymConfigApiTestCase):
    def create(self, user, **body):
        return self.as_user(user).post(URL, body, format='json')

    def test_only_a_manager_of_the_gym_can_use_versions(self):
        for user in (self.member, self.trainer):
            assert self.as_user(user).get(URL).status_code == 403
            assert self.create(user, name='x').status_code == 403

    def test_create_from_live_and_list_marks_the_live_one(self):
        GymEconomyOverride.objects.create(gym=self.gym, section='earn', key='session_complete', value='20000')
        created = self.create(self.manager, name='Current', from_live=True)
        assert created.status_code == 201
        assert created.data['values'] == {'earn.session_complete': '20000'}
        assert created.data['is_live'] is True
        empty = self.create(self.manager, name='Blank')
        assert empty.data['values'] == {} and empty.data['is_live'] is False
        listing = self.as_user(self.manager).get(URL).data
        assert listing['live'] == {'earn.session_complete': '20000'}
        assert {v['name'] for v in listing['versions']} == {'Current', 'Blank'}

    def test_versions_are_scoped_to_the_gym(self):
        version = self.create(self.manager, name='Mine').data
        client = self.as_user(self.outsider_manager)
        assert client.patch(f'{URL}{version["id"]}/', {'name': 'x'}, format='json').status_code == 404
        assert client.delete(f'{URL}{version["id"]}/').status_code == 404
        assert client.post(f'{URL}{version["id"]}/publish/').status_code == 404
        assert client.get(URL).data['versions'] == []

    def test_set_validates_keys_and_values(self):
        version = self.create(self.manager, name='Draft').data
        url = f'{URL}{version["id"]}/'
        client = self.as_user(self.manager)
        ok = client.patch(url, {'set': {'earn.per_pr': 3000, 'policy.coins_spendable': True}}, format='json')
        assert ok.status_code == 200
        assert ok.data['values'] == {'earn.per_pr': '3000', 'policy.coins_spendable': 'true'}
        for bad in (
            {'nope.per_pr': 1},
            {'earn.nope': 1},
            {'earn.per_pr': 'abc'},
            {'earn.per_pr': -5},
            {'policy.coins_spendable': 'maybe'},
            {'policy.finished_screen_mode': 'sometimes'},
        ):
            assert client.patch(url, {'set': bad}, format='json').status_code == 400, bad
        again = client.patch(url, {'reset': ['earn.per_pr'], 'name': 'Renamed'}, format='json')
        assert again.data['values'] == {'policy.coins_spendable': 'true'} and again.data['name'] == 'Renamed'

    def test_publish_replaces_live_and_saves_what_was_live(self):
        GymEconomyOverride.objects.create(gym=self.gym, section='earn', key='session_complete', value='20000')
        GymEconomyOverride.objects.create(gym=self.gym, section='earn', key='per_pr', value='1')
        draft = self.create(self.manager, name='Generous', values={'shop.water_unlock': 100}).data
        response = self.as_user(self.manager).post(f'{URL}{draft["id"]}/publish/')
        assert response.status_code == 200
        live = {f'{o.section}.{o.key}': o.value for o in GymEconomyOverride.objects.filter(gym=self.gym)}
        assert live == {'shop.water_unlock': '100'}
        assert response.data['published']['is_live'] is True
        snapshot = response.data['snapshot']
        assert snapshot['values'] == {'earn.session_complete': '20000', 'earn.per_pr': '1'}
        assert snapshot['name'].startswith('Live before publishing Generous')
        assert GymEconomyVersion.objects.get(id=draft['id']).published_at is not None

    def test_publishing_back_the_snapshot_does_not_pile_up_snapshots(self):
        GymEconomyOverride.objects.create(gym=self.gym, section='earn', key='per_pr', value='1')
        draft = self.create(self.manager, name='B', values={'earn.per_pr': 9}).data
        client = self.as_user(self.manager)
        snapshot = client.post(f'{URL}{draft["id"]}/publish/').data['snapshot']
        second = client.post(f'{URL}{snapshot["id"]}/publish/')
        assert second.data['snapshot'] is None
        assert GymEconomyVersion.objects.filter(gym=self.gym).count() == 2

    def test_publish_leaves_other_gyms_alone(self):
        GymEconomyOverride.objects.create(gym=self.other_gym, section='earn', key='per_pr', value='7')
        draft = self.create(self.manager, name='x', values={'earn.per_pr': 9}).data
        self.as_user(self.manager).post(f'{URL}{draft["id"]}/publish/')
        assert GymEconomyOverride.objects.get(gym=self.other_gym).value == '7'

    def test_delete(self):
        draft = self.create(self.manager, name='x').data
        assert self.as_user(self.manager).delete(f'{URL}{draft["id"]}/').status_code == 204
        assert GymEconomyVersion.objects.count() == 0

    def test_name_is_required(self):
        assert self.create(self.manager, name='  ').status_code == 400


class EconomyRecomputeTestCase(GymConfigApiTestCase):
    def finished_session(self, user, days_ago):
        from wger.exercises.models import Exercise

        start = timezone.now() - timedelta(days=days_ago, hours=1)
        session = WorkoutSession.objects.create(user=user, datetime_start=start, datetime_end=start + timedelta(minutes=30))
        exercise = Exercise.objects.first()
        if exercise is not None:
            WorkoutLog.objects.create(user=user, session=session, exercise=exercise, repetitions=5, weight=50, date=start)
        return session

    def test_only_a_manager_can_recompute(self):
        for user in (self.member, self.trainer):
            assert self.as_user(user).post('/api/v2/gym/economy/recompute/').status_code == 403

    def test_recomputes_only_this_gyms_members_from_the_live_economy(self):
        from wger.exercises.models import Exercise

        if Exercise.objects.first() is None:
            self.skipTest('no exercise in the test database')
        mine = self.finished_session(self.member, 3)
        theirs_user = self.outsider_manager
        theirs = self.finished_session(theirs_user, 3)
        GymEconomyOverride.objects.create(gym=self.gym, section='earn', key='session_complete', value='77777')
        response = self.as_user(self.manager).post('/api/v2/gym/economy/recompute/')
        assert response.status_code == 200
        assert response.data['users'] == 1 and response.data['results'][0]['username'] == 'member'
        assert EarnedSession.objects.get(session=mine).total_copper >= 77777
        assert not EarnedSession.objects.filter(session=theirs).exists()
