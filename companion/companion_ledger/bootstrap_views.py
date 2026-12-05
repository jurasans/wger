# -*- coding: utf-8 -*-

# S-206 - the small per-user reads an app start makes, answered in one round trip. Each is dispatched to its own view
# exactly as if the app had requested it (same auth header, same query string), so permissions and payloads cannot drift
# from the per-endpoint answers the app falls back to.
import json

from django.test import RequestFactory
from django.urls import resolve
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

STARTUP_READS = (
    'instance/role/',
    'gym/role/',
    'companion/settings/',
    'companion/hide-weight/',
    'companion/simple-mode/',
    'companion/store-blocks/',
    'companion/session-comments/',
    'ledger/economy/',
    'gym/economy/',
    'ledger/balance/',
    'ledger/entitlements/',
    'ledger/inventory/?format=json&limit=1000',
    'ledger/gym-consumables/',
    'gym/checkin-items/',
    'trainer/members/',
)

_FORWARDED = ('HTTP_AUTHORIZATION', 'HTTP_HOST', 'HTTP_ACCEPT_LANGUAGE', 'HTTP_X_FORWARDED_PROTO', 'REMOTE_ADDR')


def _read(request, path):
    url, _, query = path.partition('?')
    meta = {key: request.META[key] for key in _FORWARDED if key in request.META}
    sub = RequestFactory().get(f'/api/v2/{url}', data=None, QUERY_STRING=query, **meta)
    sub.user = request.user
    match = resolve(sub.path_info)
    response = match.func(sub, *match.args, **match.kwargs)
    if hasattr(response, 'render'):
        response.render()
    body = json.loads(response.content) if response.content else None
    return {'status': response.status_code, 'body': body}


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def startup_reads(request):
    """Every read in STARTUP_READS, keyed by the path the app requests it under, with its status and body."""
    return Response({path: _read(request._request, path) for path in STARTUP_READS})
