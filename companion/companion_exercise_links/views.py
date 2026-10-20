# -*- coding: utf-8 -*-

# wger-companion S-162. Anyone signed in reads the links; adding and removing follow wger's own rule for exercise photos
# and videos (CanContributeExercises: trusted users and exercise editors add, only exercise admins delete).
from urllib.parse import urlsplit

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.exercises.api.permissions import CanContributeExercises
from wger.exercises.models import Exercise

from .models import ExerciseVideoLink


def _row(link: ExerciseVideoLink) -> dict:
    return {'id': link.pk, 'exercise': link.exercise_id, 'url': link.url}


def _clean_url(value) -> str | None:
    """https only: the client embeds or opens these, so a javascript:/data: scheme must never be stored."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    parts = urlsplit(value)
    return value if parts.scheme == 'https' and parts.netloc and len(value) <= 500 else None


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated, CanContributeExercises])
def links(request):
    if request.method == 'GET':
        exercise = request.query_params.get('exercise')
        if not (exercise or '').isdigit():
            return Response({'detail': 'bad_exercise'}, status=status.HTTP_400_BAD_REQUEST)
        return Response([_row(link) for link in ExerciseVideoLink.objects.filter(exercise_id=int(exercise))])

    url = _clean_url(request.data.get('url'))
    if url is None:
        return Response({'detail': 'bad_url'}, status=status.HTTP_400_BAD_REQUEST)
    exercise = Exercise.objects.filter(pk=request.data.get('exercise') if str(request.data.get('exercise')).isdigit() else 0).first()
    if exercise is None:
        return Response({'detail': 'bad_exercise'}, status=status.HTTP_400_BAD_REQUEST)
    link, _ = ExerciseVideoLink.objects.get_or_create(exercise=exercise, url=url, defaults={'added_by': request.user})
    return Response(_row(link), status=status.HTTP_201_CREATED)


@api_view(['DELETE'])
@permission_classes([IsAuthenticated, CanContributeExercises])
def link_detail(request, link_id):
    deleted, _ = ExerciseVideoLink.objects.filter(pk=link_id).delete()
    return Response(status=status.HTTP_204_NO_CONTENT if deleted else status.HTTP_404_NOT_FOUND)
