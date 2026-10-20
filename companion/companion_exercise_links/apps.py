# -*- coding: utf-8 -*-

# wger-companion S-162 - exercise videos given as a link (YouTube etc.) next to wger's own uploaded-file videos. Same
# registration pattern as the other companion apps (INSTALLED_APPS in settings/companion.py).
from django.apps import AppConfig


class CompanionExerciseLinksConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'wger.companion_exercise_links'
    label = 'companion_exercise_links'
