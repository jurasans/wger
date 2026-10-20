# -*- coding: utf-8 -*-

# wger-companion S-47 - test-instance-only helpers (seed, per-test user
# clones, server-side fixtures the public API can't create). Only ever in
# INSTALLED_APPS via settings/companion_testenv.py; production never loads it.
from django.apps import AppConfig


class CompanionTestenvConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wger.companion_testenv'
    label = 'companion_testenv'
