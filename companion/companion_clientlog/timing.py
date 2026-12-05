"""Per-request server timing: a Server-Timing header (Chrome DevTools > Network > Timing) that nginx also writes to
its access log, plus a log line for any request slower than COMPANION_SLOW_REQUEST_MS."""

import logging
import time

from django.conf import settings
from django.db import connection

logger = logging.getLogger('wger.companion.timing')


class ServerTimingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.slow_ms = getattr(settings, 'COMPANION_SLOW_REQUEST_MS', 1000)

    def __call__(self, request):
        db = {'ms': 0.0, 'count': 0}

        def count_query(execute, sql, params, many, context):
            started = time.perf_counter()
            try:
                return execute(sql, params, many, context)
            finally:
                db['ms'] += (time.perf_counter() - started) * 1000
                db['count'] += 1

        started = time.perf_counter()
        with connection.execute_wrapper(count_query):
            response = self.get_response(request)
        app_ms = (time.perf_counter() - started) * 1000

        response['Server-Timing'] = f'app;dur={app_ms:.1f}, db;dur={db["ms"]:.1f};desc="{db["count"]} queries"'
        if app_ms >= self.slow_ms:
            logger.warning('slow request %s %s %s: %.0f ms, db %.0f ms in %d queries', request.method, request.path,
                           response.status_code, app_ms, db['ms'], db['count'])
        return response
