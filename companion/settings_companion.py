# -*- coding: utf-8 -*-

# Activates the companion-app trainer-mode endpoints (SPEC.md §14am) and the
# S-15/S-16 ledger app without touching the image's own settings/main.py.
# Overrides ROOT_URLCONF to point at wger.companion_api, a brand-new module
# (see companion/companion_api.py) that only *adds* routes on top of the
# image's own wger.urls rather than replacing it, and appends
# wger.companion_ledger to INSTALLED_APPS - so nothing here needs updating
# when the base image's real settings.main or urls.py change.
#
# Mounted into the container as settings/companion.py and activated via
# DJANGO_SETTINGS_MODULE=settings.companion (set only for the `web` service
# in docker-compose.override.yml); celery keeps the image's default
# settings.main since it never serves these routes or runs these migrations.

# wger
import importlib.util
import os

from .main import *  # noqa: F401,F403

ROOT_URLCONF = 'wger.companion_api'

# A refresh token is reused, not rotated on every refresh: a refresh whose response is lost (page reload mid-request, a
# deploy) used to consume the token and log the user out. The token's lifetime (REFRESH_TOKEN_LIFETIME, hours) is now a
# hard cap from login, and the client keeps its token when the response omits one.
HEADLESS_JWT_ROTATE_REFRESH_TOKEN = False

# S-15/S-16 - companion/companion_ledger/ (LedgerEntry, ItemDefinition).
# S-25/S-37 - companion/companion_gym/ (GymEconomyOverride, GymCheckInItem,
# MemberItemOptOut). Appended, never inserted first/replacing the list, so
# this can never shadow or reorder any of wger's own apps.
# S-7 - companion/companion_settings/ (per-user settings blob).
# S-63 - companion/companion_routine_versions/ (routine version history).
# S-136 - companion/companion_clientlog/ (client error reports; also needed by celery for its retention task).
# S-141 - companion/companion_push/ (web push; also needed by celery so tasks can send).
# S-162 - companion/companion_exercise_links/ (exercise videos given as a link).
# S-11 - companion/companion_trophies/ (extra trophy checkers + seed rows + admin API); also needed by celery.
INSTALLED_APPS = [*INSTALLED_APPS, 'wger.companion_ledger', 'wger.companion_gym', 'wger.companion_trophies', 'wger.companion_settings', 'wger.companion_routine_versions', 'wger.companion_clientlog', 'wger.companion_push']
# Only once its folder is mounted: a new bind mount exists only after the containers are recreated, and a process started
# in between (manage.py, a restart) must not die on the import.
if importlib.util.find_spec('wger.companion_exercise_links'):
    INSTALLED_APPS.append('wger.companion_exercise_links')

# S-130 - ticket webhooks refuse private/internal addresses (localhost, LAN, cloud metadata) so a user-supplied URL
# cannot probe this server's network. The instance admin sets COMPANION_WEBHOOK_ALLOW_PRIVATE=true in the container
# environment to allow them (e.g. a Home Assistant on the same LAN).
COMPANION_WEBHOOK_ALLOW_PRIVATE = os.environ.get('COMPANION_WEBHOOK_ALLOW_PRIVATE', '').lower() in ('1', 'true', 'yes')

# Reuse each worker thread's database connection: opening one costs ~10 ms, more than most requests' queries.
DATABASES['default']['CONN_MAX_AGE'] = 60  # noqa: F405
DATABASES['default']['CONN_HEALTH_CHECKS'] = True  # noqa: F405

# Outermost, so the Server-Timing header covers every other middleware too.
MIDDLEWARE = ['wger.companion_clientlog.timing.ServerTimingMiddleware', *MIDDLEWARE]  # noqa: F405

# S-143 - gym trainers/managers may add and edit exercises through wger's own exercise API (see the backend's module).
AUTHENTICATION_BACKENDS = (*AUTHENTICATION_BACKENDS, 'wger.companion_gym.exercise_permissions.GymRoleExerciseBackend')

# Custom foods' backing ingredients and members' personal serving units stay out of everyone else's ingredient API.
REST_FRAMEWORK = {  # noqa: F405
    **REST_FRAMEWORK,  # noqa: F405
    'DEFAULT_FILTER_BACKENDS': (*REST_FRAMEWORK['DEFAULT_FILTER_BACKENDS'], 'wger.companion_gym.privacy.HidePrivateFoodsBackend'),  # noqa: F405
}
