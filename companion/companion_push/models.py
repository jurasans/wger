# -*- coding: utf-8 -*-
from django.conf import settings
from django.db import models

KINDS = ('routine_changed', 'ticket_redeemed', 'streak_risk', 'session_forgotten', 'session_comment')


def default_kinds():
    return {kind: True for kind in KINDS}


class PushSubscription(models.Model):
    """One browser/device endpoint. `endpoint` is the push service URL and is globally unique; re-subscribing from
    another account on the same device moves it to that account."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_push_subscriptions')
    endpoint = models.TextField(unique=True)
    p256dh = models.CharField(max_length=200)
    auth = models.CharField(max_length=100)
    user_agent = models.CharField(max_length=300, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    last_ok_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'companion_push'


class PushPreference(models.Model):
    """Per-user opt-in switches. `kinds` has one boolean per notification kind; quiet hours are local hours in the
    user's own time zone (the window may wrap midnight, e.g. 22 -> 7)."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_push_preference')
    kinds = models.JSONField(default=default_kinds)
    quiet_start = models.PositiveSmallIntegerField(null=True, blank=True)
    quiet_end = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        app_label = 'companion_push'


class PushGymSwitch(models.Model):
    """A manager's gym-wide switch. No row means on; an off gym switch wins over any member's own opt-in."""

    gym_id = models.IntegerField(unique=True)
    enabled = models.BooleanField(default=True)

    class Meta:
        app_label = 'companion_push'


class PushSent(models.Model):
    """What was already sent for a (user, kind, key) so a repeating trigger fires once: the day for a streak warning, a
    ten-minute bucket per routine for trainer edits."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_push_sent')
    kind = models.CharField(max_length=32)
    key = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_push'
        constraints = [models.UniqueConstraint(fields=['user', 'kind', 'key'], name='companion_push_sent_once')]
