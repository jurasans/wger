# -*- coding: utf-8 -*-
from django.conf import settings
from django.db import models


class RoutineVersion(models.Model):
    """One snapshot of a routine. `routine_id` is a plain integer, not a FK: history must not vanish in a cascade when
    wger deletes the routine, and ownership is the row's own `user`. `yaml` and `checksum` come from the SPA (the
    server never parses the document), so a client can only ever write its own history."""

    KINDS = [(k, k) for k in ('baseline', 'edit', 'apply', 'import', 'restore')]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_routine_versions')
    routine_id = models.PositiveIntegerField(db_index=True)
    number = models.PositiveIntegerField()
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    restored_from = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='restores')
    yaml = models.TextField()
    checksum = models.CharField(max_length=16)
    kind = models.CharField(max_length=16, choices=KINDS)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    author_name = models.CharField(max_length=150)
    message = models.CharField(max_length=200, blank=True, default='')
    tag = models.CharField(max_length=40, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'companion_routine_versions'
        ordering = ['-number']
        constraints = [models.UniqueConstraint(fields=['user', 'routine_id', 'number'], name='companion_routine_version_number')]


class RoutineRevision(models.Model):
    """S-135 - how many times a routine's structure has been saved. A plain counter per routine (integer id, like
    RoutineVersion) that a client polls to learn someone else changed the routine; the bump lives in signals.py."""

    routine_id = models.PositiveIntegerField(unique=True)
    number = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'companion_routine_versions'


class SlotEntryAlternative(models.Model):
    """S-207 - a trainer's pick of a stand-in exercise for one routine exercise (a slot entry), at most 4, in `order`."""

    slot_entry = models.ForeignKey('manager.SlotEntry', on_delete=models.CASCADE, related_name='companion_alternatives')
    exercise = models.ForeignKey('exercises.Exercise', on_delete=models.CASCADE, related_name='+')
    order = models.PositiveSmallIntegerField()

    class Meta:
        app_label = 'companion_routine_versions'
        ordering = ('order', 'id')
        constraints = [models.UniqueConstraint(fields=['slot_entry', 'exercise'], name='companion_slot_entry_alternative_unique')]
