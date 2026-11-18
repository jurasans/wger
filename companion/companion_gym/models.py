# -*- coding: utf-8 -*-

# wger-companion S-25/S-37. Gated by wger's own existing gym.manage_gym
# permission - no new role (confirmed: wger already has a built-in gym
# manager permission, use it directly).
import uuid

from django.conf import settings
from django.db import models

from wger.gym.models import Gym


class GymEconomyOverride(models.Model):
    """S-37 - per-gym override of one economy.csv key. A gym with no rows
    here uses the app-wide defaults (economy.generated.ts) unchanged - this
    table only ever holds what a manager actually changed, so "migration"
    is just this table existing, not backfilling every gym. `section`/`key`
    mirror economy.csv's own columns exactly (currency/earn/streak/level/
    badge/policy); `value` stays a string, same as the CSV - the SPA parses
    it per its own per-section type rules (economyCodegen.mjs), this table
    doesn't need to know bool vs int vs enum."""

    gym = models.ForeignKey(Gym, on_delete=models.CASCADE, related_name='economy_overrides')
    section = models.CharField(max_length=32)
    key = models.CharField(max_length=64)
    value = models.CharField(max_length=200)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'companion_gym'
        unique_together = [('gym', 'section', 'key')]


class GymCheckInItem(models.Model):
    """S-25 - a gym-manager-defined pre/post-workout or daily/bi-weekly
    check-in item. Every answer upserts into ONE wger measurement metric
    named after the item (confirmed: one metric per item, manager sets
    unit/value_type when defining it)."""

    class Kind(models.TextChoices):
        PRE = 'pre', 'Pre-workout'
        POST = 'post', 'Post-workout'
        DAILY = 'daily', 'Daily'
        BIWEEKLY = 'biweekly', 'Bi-weekly'

    class ValueType(models.TextChoices):
        NUMBER = 'number', 'Number'
        SCALE_1_5 = 'scale_1_5', '1-5 scale'
        YES_NO = 'yes_no', 'Yes/No'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    gym = models.ForeignKey(Gym, on_delete=models.CASCADE, related_name='checkin_items')
    kind = models.CharField(max_length=16, choices=Kind.choices)
    name = models.CharField(max_length=100)
    unit = models.CharField(max_length=32, blank=True)
    value_type = models.CharField(max_length=16, choices=ValueType.choices)
    order = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)
    # Non-empty marks a built-in item (see defaults.py), seeded lazily per gym.
    default_key = models.CharField(max_length=32, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['kind', 'order', 'created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['gym', 'default_key'],
                condition=~models.Q(default_key=''),
                name='companion_gym_checkin_default_unique',
            )
        ]


class MemberItemOptOut(models.Model):
    """S-25 - a member opting out of one specific gym check-in item.
    All-at-once opt-out is derived client-side (opted out of every item
    currently returned for the gym), not a separate flag - keeps this
    table the single source of truth with no risk of the two disagreeing."""

    item = models.ForeignKey(GymCheckInItem, on_delete=models.CASCADE, related_name='opt_outs')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_checkin_opt_outs')

    class Meta:
        app_label = 'companion_gym'
        unique_together = [('item', 'user')]


class GymTicketDefinition(models.Model):
    """S-57 - a ticket a gym's manager/trainer defines and sells in the Store
    to that gym's members. Gym-scoped, so unlike a member's personal ticket
    (a ledger event on their own account) it needs a table every member of
    the gym can read. Bought copies are ordinary ledger purchases of
    `gymticket:<id>` - the ledger stays the only place ownership lives."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    gym = models.ForeignKey(Gym, on_delete=models.CASCADE, related_name='ticket_definitions')
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=500, blank=True)
    price_copper = models.PositiveIntegerField()
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['created_at']


class GymEconomyVersion(models.Model):
    """S-137 - a named set of economy settings a manager keeps as a draft and can publish to the gym's live economy.
    `values` holds only what differs from the app-wide defaults, keyed 'section.key' with string values, exactly like
    the GymEconomyOverride rows it is published into."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    gym = models.ForeignKey(Gym, on_delete=models.CASCADE, related_name='economy_versions')
    name = models.CharField(max_length=100)
    values = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['-updated_at']


class MemberInvite(models.Model):
    """S-150 - a one-time link for a member to set their own password, so a trainer never knows it. Only the SHA-256 of
    the token is stored; the plain token is shown once to whoever created or reset the account."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='member_invites')
    token_hash = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+', editable=False
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'companion_gym'


class MemberAuditEntry(models.Model):
    """S-150 - who created, edited, deactivated or removed a member account. The target's username is copied so the
    entry survives a hard delete."""

    gym = models.ForeignKey(Gym, on_delete=models.CASCADE, related_name='member_audit')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    actor_username = models.CharField(max_length=150)
    target_username = models.CharField(max_length=150)
    action = models.CharField(max_length=32)
    detail = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['-created_at']


class DocumentVisibility(models.Model):
    """S-151 - whether a member may read a document staff uploaded about them. wger's UserDocument has no such flag
    and is never edited, so the flag lives beside it; a document without a row is staff-only."""

    document = models.OneToOneField('gym.UserDocument', on_delete=models.CASCADE, related_name='companion_visibility')
    visible_to_member = models.BooleanField(default=False)

    class Meta:
        app_label = 'companion_gym'


class MemberStoreBlock(models.Model):
    """S-202 - a store feature a trainer switched off for one member. No row means the member may buy it."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_store_blocks')
    item_key = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_gym'
        unique_together = [('user', 'item_key')]


class MemberWeightHidden(models.Model):
    """S-203 - the member's body weight is hidden from their own screens by a trainer. No row means it is shown."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_weight_hidden')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_gym'


class MemberSimpleMode(models.Model):
    """A trainer switched the member's app to simple mode: no locked features, no plan notes, an exercise picture on
    start. No row means the full app."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_simple_mode')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_gym'


class SessionComment(models.Model):
    """S-170 - a comment a trainer left on a member's workout session. The member reads these under the session, in the
    Actions screen and as a push; `read_at` is when the member opened them."""

    session = models.ForeignKey('manager.WorkoutSession', on_delete=models.CASCADE, related_name='companion_comments')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    author_name = models.CharField(max_length=150)
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['created_at']


class SavedMeal(models.Model):
    """S-167 - a named set of foods a member logs in one tap. Logging writes ordinary diary entries, so this table only
    remembers the recipe; editing it changes future logs only."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_saved_meals')
    name = models.CharField(max_length=60)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['name', 'id']


class SavedMealItem(models.Model):
    meal = models.ForeignKey(SavedMeal, on_delete=models.CASCADE, related_name='items')
    ingredient = models.ForeignKey('nutrition.Ingredient', on_delete=models.CASCADE, related_name='+')
    # Grams, or a count of `weight_unit` (an IngredientWeightUnit id) when the food was saved in a serving unit.
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    weight_unit = models.IntegerField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['order', 'id']


class CustomFood(models.Model):
    """A named collection of ingredients logged as ONE diary item. `ingredient` is a hidden backing wger Ingredient with
    per-100g values computed from the items, because a diary entry needs a real ingredient. Editing makes a new backing
    ingredient and repoints this row; the old one stays so past diary entries keep their numbers."""

    PORTION_CHOICES = [('grams', 'grams'), ('units', 'units')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_custom_foods')
    name = models.CharField(max_length=60)
    portion_type = models.CharField(max_length=5, choices=PORTION_CHOICES)
    unit_name = models.CharField(max_length=40, default='serving')
    unit_count = models.PositiveIntegerField(default=1)
    cooked_weight_g = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    # The weight the backing ingredient's per-100g values are measured over.
    total_grams = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    ingredient = models.ForeignKey('nutrition.Ingredient', on_delete=models.CASCADE, related_name='+')
    weight_unit = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['name', 'id']


class CustomFoodItem(models.Model):
    food = models.ForeignKey(CustomFood, on_delete=models.CASCADE, related_name='items')
    ingredient = models.ForeignKey('nutrition.Ingredient', on_delete=models.CASCADE, related_name='+')
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    weight_unit = models.IntegerField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        app_label = 'companion_gym'
        ordering = ['order', 'id']


class PersonalUnit(models.Model):
    """A serving unit a member made for any food ("my mug = 350 g"). Backed by a real IngredientWeightUnit so diary
    entries can reference it; wger's LogItem FK cascades, so removing one only sets `retired_at` and the row stays for
    old entries. Editing retires the old row and makes a new one."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_personal_units')
    unit = models.OneToOneField('nutrition.IngredientWeightUnit', on_delete=models.CASCADE, related_name='personal')
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'companion_gym'
