# -*- coding: utf-8 -*-

# wger-companion S-63 - per-user, per-routine version history (canonical YAML snapshots). Same registration pattern as
# companion_settings (INSTALLED_APPS in settings/companion.py).
from django.apps import AppConfig


class CompanionRoutineVersionsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wger.companion_routine_versions'
    label = 'companion_routine_versions'

    def ready(self):
        from . import set_types, signals

        signals.connect()
        set_types.register_cooldown()
