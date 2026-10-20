# -*- coding: utf-8 -*-

# wger-companion S-141 - web push: device subscriptions, per-user preferences, a gym-level switch and the sender. Same
# registration pattern as the other companion apps (INSTALLED_APPS in settings/companion.py).
from django.apps import AppConfig


class CompanionPushConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wger.companion_push'
    label = 'companion_push'
