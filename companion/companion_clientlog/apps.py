# -*- coding: utf-8 -*-

# wger-companion S-136 - client error observability. Registered via INSTALLED_APPS in settings/companion.py; also loaded
# by celery (retention task), same as companion_ledger's webhook tasks.
from django.apps import AppConfig


class CompanionClientlogConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wger.companion_clientlog'
    label = 'companion_clientlog'
