# -*- coding: utf-8 -*-

# wger-companion S-11 - additive trophy checkers, seed rows and the instance-admin trophy API on top of wger's own
# trophies app (wger/trophies). Nothing in wger/trophies is edited: the checkers register into its CheckerRegistry at
# startup and the rows are ordinary Trophy rows, so an upstream upgrade never conflicts with this.
#
# Must be installed for EVERY process that evaluates trophies, not just `web`: with USE_CELERY the evaluation runs in
# celery_worker, which would otherwise log "No checker found" for each of these and never award them.
from django.apps import AppConfig


class CompanionTrophiesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wger.companion_trophies'
    label = 'companion_trophies'

    def ready(self):
        from wger.trophies.checkers.registry import CheckerRegistry

        from .checkers import COMPANION_CHECKERS

        for key, checker in COMPANION_CHECKERS.items():
            CheckerRegistry.register(key, checker)
