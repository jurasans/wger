# -*- coding: utf-8 -*-
from django.urls import path

from . import views

urlpatterns = [
    path('api/v2/companion/push/', views.push_config, name='companion_push_config'),
    path('api/v2/companion/push/preferences/', views.push_preferences, name='companion_push_preferences'),
    path('api/v2/companion/push/subscription/', views.push_subscription, name='companion_push_subscription'),
    path('api/v2/companion/push/test/', views.push_test, name='companion_push_test'),
    path('api/v2/companion/push/gym/', views.push_gym, name='companion_push_gym'),
]
