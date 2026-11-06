# -*- coding: utf-8 -*-

# S-204 - a trainer enters and reads a member's body weight.
from wger.measurements.models import Measurement

from .models import MemberAuditEntry
from .tests import GymConfigApiTestCase

URL = '/api/v2/trainer/members/{}/weight/'


class MemberWeightApiTest(GymConfigApiTestCase):
    def post(self, user, member, **body):
        return self.as_user(user).post(URL.format(member.id), body, format='json')

    def test_a_trainer_logs_a_weight_the_member_then_has_on_their_own_account(self):
        res = self.post(self.trainer, self.member, weight='61.5', date='2026-10-01')
        assert res.status_code == 201 and res.data['weight'] == '61.50'
        listed = self.as_user(self.trainer).get(URL.format(self.member.id)).data
        assert [row['weight'] for row in listed] == ['61.50']
        own = self.as_user(self.member).get('/api/v2/weightentry/').json()['results']
        assert [row['weight'] for row in own] == ['61.50']
        entry = Measurement.body_weight_for(self.member).get()
        assert entry.extra_data['entered_by'] == 'trainer'

    def test_a_second_entry_for_the_same_day_updates_it(self):
        self.post(self.trainer, self.member, weight='61.5', date='2026-10-01')
        res = self.post(self.trainer, self.member, weight='62', date='2026-10-01')
        assert res.status_code == 200 and res.data['weight'] == '62.00'
        assert Measurement.body_weight_for(self.member).count() == 1
        assert self.post(self.trainer, self.member, weight='63', date='2026-10-02').status_code == 201
        assert Measurement.body_weight_for(self.member).count() == 2

    def test_the_date_defaults_to_today(self):
        assert self.post(self.trainer, self.member, weight='70').status_code == 201

    def test_only_trainers_of_the_same_gym_may_use_it(self):
        assert self.post(self.member, self.member, weight='60').status_code == 403
        assert self.post(self.outsider_manager, self.member, weight='60').status_code == 404
        assert self.as_user(self.member).get(URL.format(self.member.id)).status_code == 403
        assert not Measurement.body_weight_for(self.member).exists()

    def test_bad_weights_and_dates_are_rejected(self):
        assert self.post(self.trainer, self.member, weight='abc').status_code == 400
        assert self.post(self.trainer, self.member, weight='5000').status_code == 400
        assert self.post(self.trainer, self.member).status_code == 400
        assert self.post(self.trainer, self.member, weight='60', date='not-a-date').status_code == 400
        assert not Measurement.body_weight_for(self.member).exists()

    def test_each_entry_is_audited(self):
        self.post(self.trainer, self.member, weight='61.5', date='2026-10-01')
        entry = MemberAuditEntry.objects.get(action='weight_logged')
        assert entry.target_username == 'member' and entry.detail == '2026-10-01'
