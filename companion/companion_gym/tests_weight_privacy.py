# -*- coding: utf-8 -*-

# S-203 - a trainer hides a member's body weight; the member and the roster can read the flag.
from .models import MemberAuditEntry, MemberWeightHidden
from .tests import GymConfigApiTestCase

URL = '/api/v2/trainer/members/{}/hide-weight/'


class WeightHiddenApiTest(GymConfigApiTestCase):
    def put(self, user, member, hidden):
        return self.as_user(user).put(URL.format(member.id), {'hidden': hidden}, format='json')

    def test_a_trainer_hides_and_shows_a_members_weight(self):
        assert self.as_user(self.member).get('/api/v2/companion/hide-weight/').data == {'hidden': False}
        assert self.put(self.trainer, self.member, True).data == {'hidden': True}
        assert self.as_user(self.member).get('/api/v2/companion/hide-weight/').data == {'hidden': True}
        assert self.as_user(self.trainer).get('/api/v2/trainer/members/hide-weight/').data == {'hidden': [self.member.id]}
        assert self.put(self.trainer, self.member, True).status_code == 200
        assert MemberWeightHidden.objects.count() == 1
        assert self.put(self.trainer, self.member, False).data == {'hidden': False}
        assert not MemberWeightHidden.objects.exists()

    def test_only_trainers_of_the_same_gym_may_change_or_list_it(self):
        assert self.put(self.member, self.member, True).status_code == 403
        assert self.put(self.outsider_manager, self.member, True).status_code == 404
        assert self.as_user(self.member).get('/api/v2/trainer/members/hide-weight/').status_code == 403
        assert not MemberWeightHidden.objects.exists()

    def test_the_roster_list_only_names_this_gyms_members(self):
        self.put(self.trainer, self.member, True)
        assert self.as_user(self.outsider_manager).get('/api/v2/trainer/members/hide-weight/').data == {'hidden': []}

    def test_a_non_boolean_is_rejected_and_each_change_is_audited(self):
        res = self.as_user(self.trainer).put(URL.format(self.member.id), {'hidden': 'yes'}, format='json')
        assert res.status_code == 400
        self.put(self.trainer, self.member, True)
        entry = MemberAuditEntry.objects.get(action='weight_hidden')
        assert entry.target_username == 'member' and entry.detail == 'on'
