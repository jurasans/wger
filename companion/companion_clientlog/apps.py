# -*- coding: utf-8 -*-

# wger-companion S-136 - client error observability. Registered via INSTALLED_APPS in settings/companion.py; also loaded
# by celery (retention task), same as companion_ledger's webhook tasks.
import functools

from django.apps import AppConfig


class CompanionClientlogConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wger.companion_clientlog'
    label = 'companion_clientlog'

    def ready(self):
        from allauth.headless.tokens.strategies.jwt import internal

        # allauth re-parses the RSA private key on every token check (~175 ms of CPU on the VM), and every app request
        # checks one. The key comes from settings and never changes while the process runs.
        if not hasattr(internal._get_jwt_config, 'cache_info'):
            internal._get_jwt_config = functools.lru_cache(maxsize=1)(internal._get_jwt_config)
