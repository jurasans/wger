# -*- coding: utf-8 -*-

# wger-companion S-143 - trainers and above may contribute exercises. wger's own CanContributeExercises gate accepts
# `exercises.add_exercise`; this backend grants it (and change) to anyone holding a gym role permission, so no group
# fixture or migration is needed and wger's own exercise views stay untouched. Delete stays admin-only.
from django.contrib.auth.backends import BaseBackend

GYM_ROLE_PERMS = ('gym.gym_trainer', 'gym.manage_gym', 'gym.manage_gyms')
GRANTED_EXERCISE_PERMS = frozenset({'exercises.add_exercise', 'exercises.change_exercise'})


class GymRoleExerciseBackend(BaseBackend):
    def has_perm(self, user_obj, perm, obj=None):
        if perm not in GRANTED_EXERCISE_PERMS or not user_obj.is_active:
            return False
        return any(user_obj.has_perm(role) for role in GYM_ROLE_PERMS)
