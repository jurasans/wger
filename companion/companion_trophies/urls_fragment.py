# -*- coding: utf-8 -*-

# Imported and concatenated onto companion_api.py's own urlpatterns, same as companion_ledger's urls_fragment.py.
from django.urls import path

from . import views

urlpatterns = [
    path('api/v2/instance/role/', views.instance_role, name='instance_role'),
    path('api/v2/trophy-admin/checkers/', views.trophy_checkers, name='trophy_checkers'),
    path('api/v2/trophy-admin/trophies/', views.trophy_admin_list, name='trophy_admin_list'),
    path('api/v2/trophy-admin/trophies/<int:trophy_id>/', views.trophy_admin_detail, name='trophy_admin_detail'),
]
