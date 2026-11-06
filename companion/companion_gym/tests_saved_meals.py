# -*- coding: utf-8 -*-

# S-167 - saved meals: per-user CRUD with validation.
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language, License
from wger.nutrition.models import Ingredient

from .models import SavedMeal

URL = '/api/v2/companion/saved-meals/'


class SavedMealTest(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        self.oats = Ingredient.objects.create(name='Oats', language_id=2, energy=380, protein='13', carbohydrates='60', fat='7', license=license, license_author='t')
        self.milk = Ingredient.objects.create(name='Milk', language_id=2, energy=60, protein='3', carbohydrates='5', fat='3', license=license, license_author='t')
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def body(self, **over):
        return {'name': 'Shake', 'items': [{'ingredient': self.oats.pk, 'amount': 40}, {'ingredient': self.milk.pk, 'amount': '1.5', 'weight_unit': 7}], **over}

    def test_creates_lists_updates_and_deletes_a_saved_meal(self):
        res = self.client.post(URL, self.body(), format='json')
        assert res.status_code == 201
        meal = res.data
        assert [(i['ingredient'], i['amount'], i['weight_unit']) for i in meal['items']] == [(self.oats.pk, '40', None), (self.milk.pk, '1.5', 7)]
        assert [m['name'] for m in self.client.get(URL).data] == ['Shake']

        res = self.client.put(f"{URL}{meal['id']}/", {'name': 'Big shake', 'items': [{'ingredient': self.oats.pk, 'amount': 80}]}, format='json')
        assert res.status_code == 200 and res.data['name'] == 'Big shake' and len(res.data['items']) == 1
        assert self.client.delete(f"{URL}{meal['id']}/").status_code == 204
        assert not SavedMeal.objects.exists()

    def test_rejects_bad_names_items_amounts_and_unknown_foods(self):
        for bad in [
            self.body(name='  '),
            self.body(name='x' * 61),
            self.body(items=[]),
            self.body(items=[{'ingredient': self.oats.pk, 'amount': 0}]),
            self.body(items=[{'ingredient': self.oats.pk, 'amount': 'lots'}]),
            self.body(items=[{'ingredient': 987654, 'amount': 5}]),
            self.body(items=[{'ingredient': self.oats.pk, 'amount': 5, 'weight_unit': 'cup'}]),
        ]:
            assert self.client.post(URL, bad, format='json').status_code == 400
        assert not SavedMeal.objects.exists()

    def test_a_member_only_sees_and_changes_their_own_meals(self):
        meal = self.client.post(URL, self.body(), format='json').data
        other = APIClient()
        other.force_authenticate(self.other)
        assert other.get(URL).data == []
        assert other.put(f"{URL}{meal['id']}/", self.body(), format='json').status_code == 404
        assert other.delete(f"{URL}{meal['id']}/").status_code == 404
        assert SavedMeal.objects.count() == 1
