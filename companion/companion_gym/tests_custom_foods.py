# -*- coding: utf-8 -*-

# Custom foods (backing ingredients, versioning, privacy) and members' personal serving units.
from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language, License
from wger.nutrition.models import Ingredient, IngredientWeightUnit, LogItem, NutritionPlan

from .models import CustomFood, PersonalUnit
from .privacy import CUSTOM_FOOD_SOURCE

FOODS = '/api/v2/companion/custom-foods/'
UNITS = '/api/v2/companion/units/'


class Base(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        license = License.objects.first() or License.objects.create(full_name='t', short_name='t', url='https://t.test')
        kw = dict(language_id=2, license=license, license_author='t')
        self.oats = Ingredient.objects.create(name='Oats', energy=400, protein='10', carbohydrates='60', carbohydrates_sugar='1', fat='8', fiber='10', **kw)
        self.milk = Ingredient.objects.create(name='Milk', energy=60, protein='3', carbohydrates='5', fat='3', **kw)
        self.cup = IngredientWeightUnit.objects.create(ingredient=self.milk, name='cup', gram=250)
        self.user = User.objects.create_user('lifter', password='x')
        self.other = User.objects.create_user('other', password='x')
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.other_client = APIClient()
        self.other_client.force_authenticate(self.other)

    def items(self):
        return [{'ingredient': self.oats.pk, 'amount': 100}, {'ingredient': self.milk.pk, 'amount': 2, 'weight_unit': self.cup.pk}]

    def food(self, **over):
        return {'name': 'Shake', 'portion_type': 'units', 'unit_name': 'shake', 'unit_count': 2, 'items': self.items(), **over}


class CustomFoodTest(Base):
    def test_units_food_splits_the_recipe_into_units(self):
        # 100 g oats + 2 cups (500 g) milk = 600 g, 2 shakes -> 300 g each.
        res = self.client.post(FOODS, self.food(), format='json')
        assert res.status_code == 201
        data = res.data
        assert data['total_grams'] == 600 and data['unit_grams'] == 300
        # 400 + 300 kcal over 600 g, one shake = half of it
        # backing energy is a whole kcal per 100 g (117), and the numbers shown match what the diary will compute
        assert data['total']['energy'] == 702 and data['per_portion']['energy'] == 351
        assert data['per_100g']['energy'] == 117
        unit = IngredientWeightUnit.objects.get(pk=data['weight_unit'])
        assert (unit.ingredient_id, unit.name, unit.gram) == (data['ingredient'], 'shake', 300)
        backing = Ingredient.objects.get(pk=data['ingredient'])
        assert backing.source_name == CUSTOM_FOOD_SOURCE and backing.name == 'Shake'
        assert backing.carbohydrates_sugar is not None and backing.sodium is None

    def test_grams_food_uses_the_cooked_weight_as_the_100g_basis(self):
        raw = self.client.post(FOODS, self.food(portion_type='grams'), format='json').data
        assert raw['weight_unit'] is None and raw['total_grams'] == 600
        cooked = self.client.post(FOODS, self.food(portion_type='grams', cooked_weight_g='350'), format='json').data
        assert cooked['total_grams'] == 350 and cooked['cooked_weight_g'] == '350'
        # 700 kcal over 350 g = 200 per 100 g, and one portion of a grams food is 100 g
        assert cooked['per_100g']['energy'] == 200 and cooked['per_portion']['energy'] == 200

    def test_validates_portion_fields_items_and_unknown_foods(self):
        for bad in [
            self.food(name=' '),
            self.food(name='x' * 61),
            self.food(portion_type='cups'),
            self.food(unit_count=0),
            self.food(unit_count=1.5),
            self.food(unit_name='x' * 41),
            self.food(items=[]),
            self.food(items=[{'ingredient': self.oats.pk, 'amount': 0}]),
            self.food(items=[{'ingredient': 987654, 'amount': 5}]),
            self.food(portion_type='grams', cooked_weight_g='0'),
            self.food(portion_type='grams', cooked_weight_g='lots'),
            # a unit that belongs to another food
            self.food(items=[{'ingredient': self.oats.pk, 'amount': 1, 'weight_unit': self.cup.pk}]),
            self.food(items=[{'ingredient': self.oats.pk, 'amount': 1, 'weight_unit': 987654}]),
        ]:
            assert self.client.post(FOODS, bad, format='json').status_code == 400, bad
        assert not CustomFood.objects.exists()

    def test_limits(self):
        for _ in range(100):
            CustomFood.objects.create(user=self.user, name='f', portion_type='grams', ingredient=self.oats)
        assert self.client.post(FOODS, self.food(), format='json').status_code == 400
        other = self.other_client.post(FOODS, self.food(items=[{'ingredient': self.oats.pk, 'amount': 1}] * 41), format='json')
        assert other.status_code == 400

    def test_editing_makes_a_new_backing_ingredient_and_keeps_history(self):
        first = self.client.post(FOODS, self.food(), format='json').data
        plan = NutritionPlan.objects.create(user=self.user, description='log', only_logging=True)
        entry = LogItem.objects.create(plan=plan, ingredient_id=first['ingredient'], weight_unit_id=first['weight_unit'], amount=1)
        res = self.client.put(f"{FOODS}{first['id']}/", self.food(items=[{'ingredient': self.oats.pk, 'amount': 50}]), format='json')
        assert res.status_code == 200
        assert res.data['ingredient'] != first['ingredient'] and res.data['weight_unit'] != first['weight_unit']
        assert CustomFood.objects.count() == 1
        entry.refresh_from_db()
        assert entry.ingredient_id == first['ingredient'] and entry.weight_unit_id == first['weight_unit']
        old = Ingredient.objects.get(pk=first['ingredient'])
        assert old.energy == 117 and IngredientWeightUnit.objects.get(pk=first['weight_unit']).gram == 300

    def test_delete_keeps_the_backing_ingredient_for_history(self):
        food = self.client.post(FOODS, self.food(), format='json').data
        plan = NutritionPlan.objects.create(user=self.user, description='log', only_logging=True)
        entry = LogItem.objects.create(plan=plan, ingredient_id=food['ingredient'], amount=100)
        assert self.client.delete(f"{FOODS}{food['id']}/").status_code == 204
        assert not CustomFood.objects.exists()
        assert Ingredient.objects.filter(pk=food['ingredient']).exists() and LogItem.objects.filter(pk=entry.pk).exists()

    def test_other_members_cannot_read_or_change_a_food(self):
        food = self.client.post(FOODS, self.food(), format='json').data
        assert self.other_client.get(FOODS).data == []
        assert self.other_client.put(f"{FOODS}{food['id']}/", self.food(), format='json').status_code == 404
        assert self.other_client.delete(f"{FOODS}{food['id']}/").status_code == 404
        assert CustomFood.objects.count() == 1

    def test_a_backing_ingredient_cannot_be_used_as_an_ingredient(self):
        food = self.client.post(FOODS, self.food(), format='json').data
        nested = self.other_client.post(FOODS, {'name': 'Spy', 'portion_type': 'grams', 'items': [{'ingredient': food['ingredient'], 'amount': 10}]}, format='json')
        assert nested.status_code == 400

    def test_backing_ingredients_stay_out_of_every_ingredient_list_and_search(self):
        food = self.client.post(FOODS, self.food(name='Secret shake'), format='json').data
        for client in (self.client, self.other_client):
            for url in ('/api/v2/ingredient/', '/api/v2/ingredientinfo/', '/api/v2/ingredient/?name__search=Secret', '/api/v2/ingredient/?name__search=Secret&language=2'):
                names = [i['name'] for i in client.get(url).data['results']]
                assert 'Secret shake' not in names, url
            assert 'Secret shake' not in [i['name'] for i in client.get('/api/v2/ingredient-sync/').data['results']]
            units = client.get('/api/v2/ingredientweightunit/').data['results']
            assert food['weight_unit'] not in [u['id'] for u in units]
        # the diary can still resolve it by id
        assert self.client.get(f"/api/v2/ingredient/{food['ingredient']}/").status_code == 200


class PersonalUnitTest(Base):
    def mug(self, **over):
        return {'ingredient': self.milk.pk, 'name': 'mug', 'gram': 350, **over}

    def unit_ids(self, client, ingredient=None):
        ingredient = ingredient or self.milk
        info = client.get(f'/api/v2/ingredientinfo/{ingredient.pk}/').data
        plain = client.get(f'/api/v2/ingredient/{ingredient.pk}/').data
        listed = next(i for i in client.get('/api/v2/ingredient/?name__search=Milk').data['results'] if i['id'] == ingredient.pk)
        assert [u['id'] for u in info['weight_units']] == [u['id'] for u in plain['weight_units']] == [u['id'] for u in listed['weight_units']]
        return [u['id'] for u in info['weight_units']]

    def test_creates_lists_and_is_visible_only_to_its_owner(self):
        res = self.client.post(UNITS, self.mug(), format='json')
        assert res.status_code == 201 and res.data['gram'] == 350 and res.data['ingredient_name'] == 'Milk'
        mug = res.data['id']
        assert mug in self.unit_ids(self.client) and self.cup.pk in self.unit_ids(self.client)
        assert mug not in self.unit_ids(self.other_client) and self.cup.pk in self.unit_ids(self.other_client)
        assert mug not in [u['id'] for u in self.other_client.get('/api/v2/ingredientweightunit/').data['results']]
        assert mug in [u['id'] for u in self.client.get('/api/v2/ingredientweightunit/').data['results']]
        assert self.other_client.get(f'/api/v2/ingredientweightunit/{mug}/').status_code == 404
        assert self.client.get(f'/api/v2/ingredientweightunit/{mug}/').status_code == 200
        assert [u['name'] for u in self.client.get(UNITS).data] == ['mug'] and self.other_client.get(UNITS).data == []

    def test_other_members_cannot_edit_or_delete_it(self):
        mug = self.client.post(UNITS, self.mug(), format='json').data['id']
        assert self.other_client.put(f'{UNITS}{mug}/', self.mug(gram=1), format='json').status_code == 404
        assert self.other_client.delete(f'{UNITS}{mug}/').status_code == 404

    def test_delete_is_soft_and_old_diary_entries_survive(self):
        mug = self.client.post(UNITS, self.mug(), format='json').data['id']
        plan = NutritionPlan.objects.create(user=self.user, description='log', only_logging=True)
        entry = LogItem.objects.create(plan=plan, ingredient=self.milk, weight_unit_id=mug, amount=1)
        assert self.client.delete(f'{UNITS}{mug}/').status_code == 204
        assert LogItem.objects.filter(pk=entry.pk, weight_unit_id=mug).exists()
        assert IngredientWeightUnit.objects.filter(pk=mug).exists() and PersonalUnit.objects.get(unit_id=mug).retired_at
        assert mug not in self.unit_ids(self.client) and self.client.get(UNITS).data == []
        # the owner can still list it (for old diary entries) with ?all=1; nobody else can
        listed = self.client.get(f'{UNITS}?all=1').data
        assert [(u['id'], u['retired']) for u in listed] == [(mug, True)]
        assert self.other_client.get(f'{UNITS}?all=1').data == []
        assert self.client.get(f'/api/v2/ingredientweightunit/{mug}/').status_code == 200
        assert self.client.put(f'{UNITS}{mug}/', self.mug(), format='json').status_code == 404

    def test_editing_makes_a_new_version_and_retires_the_old_one(self):
        mug = self.client.post(UNITS, self.mug(), format='json').data['id']
        plan = NutritionPlan.objects.create(user=self.user, description='log', only_logging=True)
        entry = LogItem.objects.create(plan=plan, ingredient=self.milk, weight_unit_id=mug, amount=2)
        res = self.client.put(f'{UNITS}{mug}/', self.mug(gram=400), format='json')
        assert res.status_code == 200 and res.data['id'] != mug and res.data['gram'] == 400
        assert IngredientWeightUnit.objects.get(pk=mug).gram == 350
        entry.refresh_from_db()
        assert entry.weight_unit_id == mug
        ids = self.unit_ids(self.client)
        assert res.data['id'] in ids and mug not in ids
        assert [u['gram'] for u in self.client.get(UNITS).data] == [400]

    def test_validation(self):
        assert self.client.post(UNITS, self.mug(), format='json').status_code == 201
        for bad in [
            self.mug(name=' '),
            self.mug(name='x' * 31),
            self.mug(gram=0),
            self.mug(gram=-5),
            self.mug(gram='heavy'),
            self.mug(gram=0.2),
            self.mug(ingredient=987654),
            self.mug(ingredient='milk'),
            self.mug(name='MUG'),
        ]:
            assert self.client.post(UNITS, bad, format='json').status_code == 400, bad
        # the same name for the same food is fine for another member, and for another food
        assert self.other_client.post(UNITS, self.mug(), format='json').status_code == 201
        assert self.client.post(UNITS, self.mug(ingredient=self.oats.pk), format='json').status_code == 201

    def test_a_deleted_name_can_be_reused_and_edits_keep_their_own_name(self):
        mug = self.client.post(UNITS, self.mug(), format='json').data['id']
        assert self.client.put(f'{UNITS}{mug}/', self.mug(gram=360), format='json').status_code == 200
        new_id = self.client.get(UNITS).data[0]['id']
        assert self.client.delete(f'{UNITS}{new_id}/').status_code == 204
        assert self.client.post(UNITS, self.mug(), format='json').status_code == 201

    def test_limit(self):
        for i in range(300):
            unit = IngredientWeightUnit.objects.create(ingredient=self.milk, name=f'u{i}', gram=1)
            PersonalUnit.objects.create(user=self.user, unit=unit)
        assert self.client.post(UNITS, self.mug(), format='json').status_code == 400

    def test_a_personal_unit_cannot_back_another_members_custom_food(self):
        mug = self.client.post(UNITS, self.mug(), format='json').data['id']
        body = {'name': 'Latte', 'portion_type': 'grams', 'items': [{'ingredient': self.milk.pk, 'amount': 1, 'weight_unit': mug}]}
        assert self.other_client.post(FOODS, body, format='json').status_code == 400
        res = self.client.post(FOODS, body, format='json')
        assert res.status_code == 201 and res.data['total_grams'] == 350


class QuickFoodTest(Base):
    def quick(self, **over):
        return {'name': 'Today bar', 'unit_name': 'bar', 'per_serving': {'energy': 204, 'protein': '15', 'carbohydrates': '18.5', 'fat': '8'}, **over}

    def test_a_serving_typed_in_directly_logs_as_one_unit_with_its_own_numbers(self):
        response = self.client.post(FOODS, self.quick(), format='json')
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body['portion_type'], 'units')
        self.assertEqual(body['unit_name'], 'bar')
        self.assertEqual(body['items'], [])
        self.assertEqual(body['per_portion']['energy'], 204)
        self.assertEqual(body['per_portion']['protein'], 15)
        self.assertEqual(body['per_portion']['carbohydrates'], 18.5)
        self.assertEqual(body['per_portion']['fat'], 8)
        unit = IngredientWeightUnit.objects.get(pk=body['weight_unit'])
        self.assertEqual((unit.name, unit.gram), ('bar', 100))
        self.assertEqual(Ingredient.objects.get(pk=body['ingredient']).source_name, CUSTOM_FOOD_SOURCE)

    def test_missing_macros_count_as_zero_and_the_unit_name_defaults(self):
        body = self.client.post(FOODS, {'name': 'Snack', 'per_serving': {'energy': 90}}, format='json').json()
        self.assertEqual(body['unit_name'], 'serving')
        self.assertEqual(body['per_portion']['protein'], 0)

    def test_a_quick_food_can_be_edited_and_keeps_old_diary_numbers(self):
        created = self.client.post(FOODS, self.quick(), format='json').json()
        edited = self.client.put(f'{FOODS}{created["id"]}/', self.quick(per_serving={'energy': 250, 'protein': 20}), format='json')
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()['per_portion']['energy'], 250)
        self.assertNotEqual(edited.json()['ingredient'], created['ingredient'])
        self.assertEqual(Ingredient.objects.get(pk=created['ingredient']).energy, 204)

    def test_invalid_quick_foods_are_refused(self):
        for bad in (
            self.quick(per_serving={'energy': 0}),
            self.quick(per_serving={'energy': 100, 'protein': -1}),
            self.quick(per_serving={'energy': 100, 'fat': '1000'}),
            self.quick(per_serving={'energy': 'lots'}),
            self.quick(per_serving='x'),
            self.quick(name=' '),
            self.quick(unit_name='x' * 41),
        ):
            self.assertEqual(self.client.post(FOODS, bad, format='json').status_code, 400, bad)
