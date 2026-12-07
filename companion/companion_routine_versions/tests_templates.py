# -*- coding: utf-8 -*-

# S-160 - listing routine templates and copying one into the caller's account.
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from wger.companion_ledger.tests_earnings import _reference_data
from wger.core.models import License
from wger.exercises.models import Exercise, ExerciseCategory
from wger.manager.models import Day, Routine, Slot, SlotEntry
from wger.manager.models.abstract_config import AbstractChangeConfig

from .models import SlotEntryAlternative

LIST = '/api/v2/companion/routine-tools/templates/'


def copy_url(pk):
    return f'/api/v2/companion/routine-tools/templates/{pk}/copy/'


class TemplateTestCase(APITestCase):
    def setUp(self):
        _reference_data()
        self.coach = User.objects.create_user('coach', password='x')
        self.user = User.objects.create_user('lifter', password='x')
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        self.exercise = Exercise.objects.create(
            category=ExerciseCategory.objects.first() or ExerciseCategory.objects.create(name='Arms'),
            license=license,
            license_author='t',
        )
        self.template = Routine.objects.create(
            user=self.coach, name='Beginner 3 day', description='Full body', start='2026-01-01', end='2026-02-05', is_template=True, is_public=True
        )
        self.day = Day.objects.create(routine=self.template, order=1, name='Day A', description='', is_rest=False)
        Day.objects.create(routine=self.template, order=2, name='Rest', description='', is_rest=True)
        slot = Slot.objects.create(day=self.day, order=1, comment='insight')
        self.entry = SlotEntry.objects.create(slot=slot, order=1, exercise=self.exercise, type='normal', comment='cue', repetition_unit_id=1, weight_unit_id=1)
        self.config_model = AbstractChangeConfig.__subclasses__()[0]
        self.config_model.objects.create(slot_entry=self.entry, iteration=1, value=8)
        self.private = Routine.objects.create(user=self.coach, name='Secret', start='2026-01-01', end='2026-02-01', is_template=True, is_public=False)
        Routine.objects.create(user=self.user, name='Plain', start='2026-01-01', end='2026-02-01')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_lists_public_templates_with_an_outline_but_not_private_ones_or_plain_routines(self):
        rows = self.client.get(LIST).data
        assert [r['name'] for r in rows] == ['Beginner 3 day']
        assert rows[0]['owner'] == 'coach' and rows[0]['mine'] is False
        assert [d['name'] for d in rows[0]['days']] == ['Day A', 'Rest']
        assert rows[0]['days'][0]['exercises'] == [self.exercise.pk] and rows[0]['days'][1]['is_rest'] is True

    def test_an_owner_also_sees_their_own_private_templates(self):
        own = APIClient()
        own.force_authenticate(self.coach)
        assert sorted(r['name'] for r in own.get(LIST).data) == ['Beginner 3 day', 'Secret']

    def test_copying_makes_an_ordinary_routine_starting_today_with_the_same_length(self):
        res = self.client.post(copy_url(self.template.pk))
        assert res.status_code == 201
        copy = Routine.objects.get(pk=res.data['id'])
        today = timezone.localdate()
        assert (copy.user_id, copy.name, copy.is_template, copy.is_public) == (self.user.pk, 'Beginner 3 day', False, False)
        assert copy.start == today and (copy.end - copy.start).days == 35
        assert list(copy.days.order_by('order').values_list('name', flat=True)) == ['Day A', 'Rest']
        new_entry = SlotEntry.objects.get(slot__day__routine=copy)
        assert (new_entry.exercise_id, new_entry.comment, new_entry.repetition_unit_id) == (self.exercise.pk, 'cue', 1)
        assert self.config_model.objects.filter(slot_entry=new_entry, iteration=1, value=8).exists()

    def test_copying_carries_the_alternatives(self):
        other = Exercise.objects.create(category=self.exercise.category, license=self.exercise.license, license_author='t')
        SlotEntryAlternative.objects.create(slot_entry=self.entry, exercise=other, order=1)
        res = self.client.post(copy_url(self.template.pk))
        new_entry = SlotEntry.objects.get(slot__day__routine_id=res.data['id'])
        assert list(new_entry.companion_alternatives.values_list('exercise_id', flat=True)) == [other.pk]

    def test_the_template_is_untouched_and_can_be_copied_again(self):
        self.client.post(copy_url(self.template.pk))
        self.client.post(copy_url(self.template.pk))
        self.template.refresh_from_db()
        assert self.template.is_template and self.template.user_id == self.coach.pk
        assert Day.objects.filter(routine=self.template).count() == 2
        assert Routine.objects.filter(user=self.user, name='Beginner 3 day').count() == 2

    def test_unreadable_or_unknown_templates_cannot_be_copied(self):
        assert self.client.post(copy_url(self.private.pk)).status_code == 404
        assert self.client.post(copy_url(999999)).status_code == 404
        assert self.client.post(copy_url(Routine.objects.get(name='Plain').pk)).status_code == 404

    def test_a_long_template_name_is_cut_to_fit(self):
        Routine.objects.filter(pk=self.template.pk).update(name='x' * 25)
        assert Routine.objects.get(pk=self.client.post(copy_url(self.template.pk)).data['id']).name == 'x' * 25
