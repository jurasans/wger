# -*- coding: utf-8 -*-
from django.urls import path

from . import views

urlpatterns = [
    path('api/v2/companion/settings/', views.user_settings, name='companion_user_settings'),
]
