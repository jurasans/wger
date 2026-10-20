# -*- coding: utf-8 -*-
import hmac

from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response


def _authorized(request) -> bool:
    key = request.headers.get('X-Testenv-Key', '')
    return getattr(settings, 'COMPANION_TESTENV', False) and hmac.compare_digest(key, settings.COMPANION_TESTENV_KEY)


def testenv_view(methods):
    def wrap(fn):
        @api_view(methods)
        @authentication_classes([])
        @permission_classes([AllowAny])
        def view(request, *args, **kwargs):
            if not _authorized(request):
                return Response(status=status.HTTP_404_NOT_FOUND)
            return fn(request, *args, **kwargs)

        view.__name__ = fn.__name__
        return view

    return wrap


@testenv_view(['GET'])
def ping(request):
    return Response({'testenv': True})


@testenv_view(['POST'])
def clone(request):
    from .recipe import clone_from_request

    return Response(clone_from_request(request.data), status=status.HTTP_201_CREATED)


@testenv_view(['POST'])
def token(request):
    """A fresh refresh token for an existing user - refresh tokens rotate on use, so each consumer mints its own."""
    from django.contrib.auth.models import User

    from wger.utils.headless_long_lived import mint_long_lived_refresh_token

    user = User.objects.get(pk=request.data['user_id'])
    return Response({'refresh': mint_long_lived_refresh_token(user, settings.HEADLESS_JWT_REFRESH_TOKEN_EXPIRES_IN)})


@testenv_view(['POST'])
def arrange(request):
    from .recipe import arrange_from_request

    return Response(arrange_from_request(request.data))
