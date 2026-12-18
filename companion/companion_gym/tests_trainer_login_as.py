# -*- coding: utf-8 -*-

# Coach mode's token mint (companion_api.trainer_login_as) refuses members holding more than the trainer does.
from django.contrib.auth.models import Group, Permission, User

from .tests import GymConfigApiTestCase, _user


class TrainerLoginAsTestCase(GymConfigApiTestCase):
    def login_as(self, actor, target):
        return self.as_user(actor).post(f'/api/v2/trainer/login-as/{target.id}/')

    def test_a_trainer_gets_a_token_for_a_plain_member_of_their_gym(self):
        res = self.login_as(self.trainer, self.member)
        assert res.status_code == 200
        assert res.data['user_id'] == self.member.id and res.data['refresh_token']

    def test_members_staff_and_other_gyms_are_refused(self):
        assert self.login_as(self.member, self.trainer).status_code == 403
        assert self.login_as(self.trainer, self.manager).status_code == 403
        assert self.login_as(self.trainer, _user('far', self.other_gym)).status_code == 404

    def test_a_member_with_a_permission_the_trainer_lacks_is_refused(self):
        self.member.user_permissions.add(Permission.objects.get(codename='delete_exercise'))
        assert self.login_as(self.trainer, self.member).status_code == 403

    def test_a_permission_through_a_group_counts_too(self):
        editors = Group.objects.create(name='editors')
        editors.permissions.add(Permission.objects.get(codename='delete_exercise'))
        self.member.groups.add(editors)
        assert self.login_as(self.trainer, self.member).status_code == 403

    def test_a_superuser_member_is_refused(self):
        User.objects.filter(pk=self.member.pk).update(is_superuser=True)
        assert self.login_as(self.trainer, self.member).status_code == 403
