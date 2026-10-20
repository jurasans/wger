# -*- coding: utf-8 -*-

# ROOT_URLCONF for the test instance: exactly production's companion_api
# routes plus the testenv endpoints.
from django.urls import path

from wger.companion_api import urlpatterns as _companion_urlpatterns

from . import views

urlpatterns = _companion_urlpatterns + [
    path('api/v2/testenv/ping/', views.ping, name='testenv_ping'),
    path('api/v2/testenv/clone/', views.clone, name='testenv_clone'),
    path('api/v2/testenv/arrange/', views.arrange, name='testenv_arrange'),
    path('api/v2/testenv/token/', views.token, name='testenv_token'),
]
