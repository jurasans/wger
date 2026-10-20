# -*- coding: utf-8 -*-
from django.urls import path

from . import views

urlpatterns = [
    path('api/v2/companion/exercise-video-links/', views.links, name='companion_exercise_video_links'),
    path('api/v2/companion/exercise-video-links/<int:link_id>/', views.link_detail, name='companion_exercise_video_link'),
]
