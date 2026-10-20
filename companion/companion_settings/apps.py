# -*- coding: utf-8 -*-

# wger-companion S-7 - a small per-user settings store (JSON blob) for companion preferences that should follow the
# user across devices. Same registration pattern as companion_ledger (INSTALLED_APPS in settings/companion.py).
from django.apps import AppConfig


class CompanionSettingsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wger.companion_settings'
    label = 'companion_settings'
