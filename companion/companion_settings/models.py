# -*- coding: utf-8 -*-
from django.conf import settings
from django.db import models


class CompanionUserSettings(models.Model):
    """One row per user; `data` is a JSON object keyed by setting group (e.g. `dashboardCards`). The server never
    interprets it - the SPA owns the shape and its migrations."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='companion_settings')
    data = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'companion_settings'
