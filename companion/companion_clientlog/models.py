# -*- coding: utf-8 -*-
from django.conf import settings
from django.db import models


class ClientErrorGroup(models.Model):
    """One row per fingerprint. The sample fields hold the latest occurrence; the per-occurrence detail (who, which
    bundle) lives in ClientErrorOccurrence so it can be pruned independently."""

    fingerprint = models.CharField(max_length=64, unique=True)
    level = models.CharField(max_length=10)
    message = models.CharField(max_length=500)
    stack = models.TextField(blank=True, default='')
    path = models.CharField(max_length=300, blank=True, default='')
    user_agent = models.CharField(max_length=300, blank=True, default='')
    bundle_hash = models.CharField(max_length=40, blank=True, default='')
    count = models.PositiveIntegerField(default=0)
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField(db_index=True)
    resolved = models.BooleanField(default=False)
    resolved_at = models.DateTimeField(null=True, blank=True)
    # Set when an occurrence arrives for a resolved group; "reappeared" alerts key off it.
    reopened_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'companion_clientlog'


class ClientErrorOccurrence(models.Model):
    group = models.ForeignKey(ClientErrorGroup, on_delete=models.CASCADE, related_name='occurrences')
    created = models.DateTimeField(db_index=True)
    # SET_NULL + a copied username: the report outlives an account deleted inside the retention window.
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    username = models.CharField(max_length=150, blank=True, default='')
    # The trainer whose session was viewing as `user`; client-asserted, so a tag for the admin to read, never an identity.
    trainer_username = models.CharField(max_length=150, blank=True, default='')
    bundle_hash = models.CharField(max_length=40, blank=True, default='', db_index=True)
    path = models.CharField(max_length=300, blank=True, default='')

    class Meta:
        app_label = 'companion_clientlog'


class ClientErrorVisit(models.Model):
    """When each staff user last opened the list, for the 'new since last visited' count."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    last_visited = models.DateTimeField()

    class Meta:
        app_label = 'companion_clientlog'


class ClientEvent(models.Model):
    """One product-analytics event (a screen view, a session started...). Unlike errors there is no grouping: the feed
    is read newest first, filtered by who did it, so rows stay flat."""

    created = models.DateTimeField(db_index=True)
    name = models.CharField(max_length=60, db_index=True)
    props = models.JSONField(default=dict, blank=True)
    path = models.CharField(max_length=300, blank=True, default='')
    bundle_hash = models.CharField(max_length=40, blank=True, default='')
    # Client-generated per page load; groups one visit's events without identifying a device.
    visit_id = models.CharField(max_length=40, blank=True, default='', db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    username = models.CharField(max_length=150, blank=True, default='', db_index=True)
    trainer_username = models.CharField(max_length=150, blank=True, default='')

    class Meta:
        app_label = 'companion_clientlog'
