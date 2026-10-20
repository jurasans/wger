# -*- coding: utf-8 -*-

# wger-companion S-47 - settings for the throwaway integration/e2e test
# instance only (companion/testenv/docker-compose.yml). Never mounted or
# selected by the production stack: it layers the test-only
# companion_testenv app (user cloning/fixtures behind a shared key) on top of
# settings.companion, which itself stays exactly what production runs.

import os

# wger
from .companion import *  # noqa: F401,F403

ROOT_URLCONF = 'wger.companion_testenv.urls'

INSTALLED_APPS = [*INSTALLED_APPS, 'wger.companion_testenv']  # noqa: F405

# Every test mints several users; the production hasher's work factor alone would dominate a clone.
PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher', *PASSWORD_HASHERS]  # noqa: F405

COMPANION_TESTENV = True
COMPANION_TESTENV_KEY = os.environ['TESTENV_KEY']
