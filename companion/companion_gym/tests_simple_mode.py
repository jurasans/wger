# -*- coding: utf-8 -*-

# A trainer switches a member to simple mode; the member and the roster can read the flag.
from .models import MemberAuditEntry, MemberSimpleMode
from .tests import GymConfigApiTestCase

URL = '/api/v2/trainer/members/{}/simple-mode/'


class SimpleModeApiTest(GymConfigApiTestCase):
    def put(self, user, member, simple):
        return self.as_user(user).put(URL.format(member.id), {'simple': simple}, format='json')

    def test_a_trainer_turns_simple_mode_on_and_off(self):
        assert self.as_user(self.member).get('/api/v2/companion/simple-mode/').data == {'simple': False}
        assert self.put(self.trainer, self.member, True).data == {'simple': True}
        assert self.as_user(self.member).get('/api/v2/companion/simple-mode/').data == {'simple': True}
        assert self.as_user(self.trainer).get('/api/v2/trainer/members/simple-mode/').data == {'simple': [self.member.id]}
        assert self.put(self.trainer, self.member, True).status_code == 200
        assert MemberSimpleMode.objects.count() == 1
        assert self.put(self.trainer, self.member, False).data == {'simple': False}
        assert not MemberSimpleMode.objects.exists()

    def test_only_trainers_of_the_same_gym_may_change_or_list_it(self):
        assert self.put(self.member, self.member, True).status_code == 403
        assert self.put(self.outsider_manager, self.member, True).status_code == 404
        assert self.as_user(self.member).get('/api/v2/trainer/members/simple-mode/').status_code == 403
        assert not MemberSimpleMode.objects.exists()

    def test_the_roster_list_only_names_this_gyms_members(self):
        self.put(self.trainer, self.member, True)
        assert self.as_user(self.outsider_manager).get('/api/v2/trainer/members/simple-mode/').data == {'simple': []}

    def test_a_non_boolean_is_rejected_and_each_change_is_audited(self):
        res = self.as_user(self.trainer).put(URL.format(self.member.id), {'simple': 'yes'}, format='json')
        assert res.status_code == 400
        self.put(self.trainer, self.member, True)
        entry = MemberAuditEntry.objects.get(action='simple_mode')
        assert entry.target_username == 'member' and entry.detail == 'on'
