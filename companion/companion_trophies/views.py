# -*- coding: utf-8 -*-

# wger-companion S-11 - instance-admin management of wger's Trophy rows, plus the instance-admin role probe. Same
# style as companion_gym/companion_ledger: plain @api_view functions, identity always request.user. Admin is wger's
# own superuser/staff flag - the role above gym manager and trainer (those are gym-scoped permissions).
import logging

from rest_framework import serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.trophies.checkers.registry import CheckerRegistry
from wger.trophies.models import Trophy
from wger.trophies.services import TrophyService

from .checkers import CHECKER_PARAMS

logger = logging.getLogger(__name__)


def _is_admin(user) -> bool:
    return bool(user.is_superuser or user.is_staff)


class TrophyAdminSerializer(serializers.ModelSerializer):
    class Meta:
        model = Trophy
        fields = (
            'id',
            'name',
            'description',
            'trophy_type',
            'checker_class',
            'checker_params',
            'is_hidden',
            'is_progressive',
            'is_repeatable',
            'is_active',
            'order',
        )
        read_only_fields = ('id',)

    def validate(self, attrs):
        checker_class = attrs.get('checker_class', getattr(self.instance, 'checker_class', None))
        params = attrs.get('checker_params', getattr(self.instance, 'checker_params', {}))
        checker = CheckerRegistry.get_checker_class(checker_class)
        if checker is None:
            raise serializers.ValidationError({'checker_class': 'Unknown checker.'})
        if not isinstance(params, dict):
            raise serializers.ValidationError({'checker_params': 'Must be an object.'})
        if not checker(user=None, trophy=None, params=params).validate_params():
            raise serializers.ValidationError({'checker_params': 'Invalid parameters for this checker.'})
        return attrs


def _reevaluate(trophy: Trophy):
    """A new or re-enabled trophy may already be earned by existing users; don't wait for their next workout."""
    if not trophy.is_active:
        return None
    try:
        return TrophyService.reevaluate_trophies(trophy_ids=[trophy.id])
    except Exception:
        logger.exception('Re-evaluating trophy %s failed', trophy.id)
        return None


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def instance_role(request):
    user = request.user
    return Response(
        {
            'is_admin': _is_admin(user),
            'can_contribute_exercises': bool(user.has_perm('exercises.add_exercise') or user.userprofile.is_trustworthy),
            'can_delete_exercises': bool(user.has_perm('exercises.delete_exercise')),
        }
    )


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def trophy_checkers(request):
    if not _is_admin(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    return Response(
        [
            {'key': key, 'params': CHECKER_PARAMS.get(key, {})}
            for key in sorted(CheckerRegistry.get_all_checkers())
            if key != 'personal_record'
        ]
    )


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def trophy_admin_list(request):
    """GET: every trophy including inactive and hidden ones. POST: create one."""
    if not _is_admin(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)

    if request.method == 'GET':
        return Response(TrophyAdminSerializer(Trophy.objects.all(), many=True).data)

    serializer = TrophyAdminSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    trophy = serializer.save()
    _reevaluate(trophy)
    return Response(TrophyAdminSerializer(trophy).data, status=status.HTTP_201_CREATED)


@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
def trophy_admin_detail(request, trophy_id):
    """Edit name / description / type / checker / params / flags / order. Never deletes: a trophy stops being
    awarded by deactivating it, and earned trophies are kept."""
    if not _is_admin(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    try:
        trophy = Trophy.objects.get(pk=trophy_id)
    except Trophy.DoesNotExist:
        return Response(status=status.HTTP_404_NOT_FOUND)

    serializer = TrophyAdminSerializer(trophy, data=request.data, partial=True)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    trophy = serializer.save()
    _reevaluate(trophy)
    return Response(TrophyAdminSerializer(trophy).data)
