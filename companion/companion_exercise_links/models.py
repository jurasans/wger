# -*- coding: utf-8 -*-
from django.conf import settings
from django.db import models


class ExerciseVideoLink(models.Model):
    """A video of an exercise that lives elsewhere (YouTube, Vimeo, ...). wger's own ExerciseVideo is a file field, so a
    link cannot be stored there without editing it."""

    exercise = models.ForeignKey('exercises.Exercise', on_delete=models.CASCADE, related_name='companion_video_links')
    url = models.URLField(max_length=500)
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name='+')
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'companion_exercise_links'
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=['exercise', 'url'], name='companion_exercise_link_once')]
