# -*- coding: utf-8 -*-
from django.urls import path

from . import alternatives_views, apply_views, copy_views, revision_views, template_views, views

urlpatterns = [
    path('api/v2/companion/routine-versions/', views.versions, name='companion_routine_versions'),
    path('api/v2/companion/routine-versions/<int:version_id>/', views.version_detail, name='companion_routine_version'),
    path('api/v2/companion/routine-tools/templates/', template_views.templates, name='companion_routine_templates'),
    path(
        'api/v2/companion/routine-tools/templates/<int:template_id>/copy/',
        template_views.copy_template,
        name='companion_routine_template_copy',
    ),
    path('api/v2/companion/routine-tools/copy-day/', copy_views.copy_day, name='companion_copy_day'),
    path('api/v2/companion/routine-tools/apply-plan/', apply_views.apply_plan, name='companion_apply_plan'),
    path('api/v2/companion/routine-tools/alternatives/', alternatives_views.routine_alternatives, name='companion_alternatives'),
    path(
        'api/v2/companion/routine-tools/alternatives/<int:entry_id>/',
        alternatives_views.entry_alternatives,
        name='companion_entry_alternatives',
    ),
    path('api/v2/companion/routine-tools/revision/', revision_views.revision, name='companion_routine_revision'),
]
