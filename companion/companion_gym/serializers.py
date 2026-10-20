# -*- coding: utf-8 -*-
from rest_framework import serializers

from .defaults import DEFAULT_CHECKIN_ITEMS
from .models import GymCheckInItem, GymEconomyOverride, GymTicketDefinition


class GymEconomyOverrideSerializer(serializers.ModelSerializer):
    class Meta:
        model = GymEconomyOverride
        fields = ['section', 'key', 'value']


class GymCheckInItemSerializer(serializers.ModelSerializer):
    opted_out = serializers.SerializerMethodField()
    is_default = serializers.SerializerMethodField()
    modified = serializers.SerializerMethodField()
    metric = serializers.SerializerMethodField()

    class Meta:
        model = GymCheckInItem
        fields = ['id', 'kind', 'name', 'unit', 'value_type', 'order', 'active', 'opted_out', 'default_key', 'is_default', 'modified', 'metric']
        read_only_fields = ['default_key']

    def validate(self, attrs):
        # A default's schedule and answer type are wired to its client card; only name/unit/active are editable.
        if self.instance and self.instance.default_key:
            for field in ('kind', 'value_type'):
                if field in attrs and attrs[field] != getattr(self.instance, field):
                    raise serializers.ValidationError({field: 'Fixed for a default item.'})
        return attrs

    def get_is_default(self, obj) -> bool:
        return bool(obj.default_key)

    def get_metric(self, obj) -> str:
        return DEFAULT_CHECKIN_ITEMS[obj.default_key]['metric'] if obj.default_key else obj.name

    def get_modified(self, obj) -> bool:
        if not obj.default_key:
            return False
        original = DEFAULT_CHECKIN_ITEMS[obj.default_key]
        return not obj.active or obj.name != original['name'] or obj.unit != original['unit']

    def get_opted_out(self, obj) -> bool:
        # Annotated onto each row by the view (a per-user set of opted-out
        # item ids) rather than a query per row here.
        return obj.id in self.context.get('opted_out_ids', set())


class GymTicketDefinitionSerializer(serializers.ModelSerializer):
    price_copper = serializers.IntegerField(min_value=1)

    class Meta:
        model = GymTicketDefinition
        fields = ['id', 'name', 'description', 'price_copper', 'enabled']
