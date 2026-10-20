# -*- coding: utf-8 -*-
from django.urls import path

from . import views

urlpatterns = [
    path('api/v2/companion/client-errors/report/', views.submit, name='companion_client_error_report'),
    path('api/v2/companion/client-errors/', views.group_list, name='companion_client_errors'),
    path('api/v2/companion/client-errors/<int:group_id>/resolve/', views.resolve, name='companion_client_error_resolve'),
    path('api/v2/companion/client-events/report/', views.submit_events, name='companion_client_events_report'),
    path('api/v2/companion/client-events/', views.event_feed, name='companion_client_events'),
]
