# -*- coding: utf-8 -*-

# wger-companion S-136 - client error reports: de-duplication, resolve/reappear, retention, throttle/size limits,
# permissions, bundle-rate alert.
import csv
import json
import os
import tempfile
from io import StringIO
from datetime import datetime, timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from wger.core.models import Language

from . import events, reports
from .models import ClientErrorGroup, ClientErrorOccurrence, ClientEvent

REPORT = '/api/v2/companion/client-errors/report/'
LIST = '/api/v2/companion/client-errors/'
STACK = 'TypeError: x is undefined\n    at render (https://companion.example.com/assets/index-AbC123xY.js:10:20)\n    at other (https://companion.example.com/assets/index-AbC123xY.js:99:1)'


def report(**overrides):
    return {'level': 'error', 'message': 'boom 42', 'stack': STACK, 'path': '/session', 'bundle_hash': 'AbC123xY', **overrides}


class FingerprintTestCase(APITestCase):
    def test_same_bug_in_two_builds_and_for_different_numbers_is_one_fingerprint(self):
        other_build = STACK.replace('AbC123xY', 'ZZZ999qq').replace(':10:20', ':11:3')
        self.assertEqual(reports.fingerprint('error', 'boom 42', STACK), reports.fingerprint('error', 'boom 7', other_build))

    def test_different_top_frame_or_level_is_a_different_fingerprint(self):
        other_frame = STACK.replace('at render', 'at renderOther')
        self.assertNotEqual(reports.fingerprint('error', 'boom', STACK), reports.fingerprint('error', 'boom', other_frame))
        self.assertNotEqual(reports.fingerprint('error', 'boom', STACK), reports.fingerprint('warning', 'boom', STACK))

    def test_sanitise_strips_control_characters_and_rejects_empty_messages(self):
        clean = reports.sanitise({'message': 'a\x00b\x07c', 'trainer_username': 'c\x00oach', 'bundle_hash': '../etc'})
        self.assertEqual(clean['message'], 'abc')
        self.assertEqual(clean['trainer_username'], 'coach')
        self.assertEqual(clean['bundle_hash'], '')
        self.assertIsNone(reports.sanitise({'message': '   '}))
        self.assertIsNone(reports.sanitise(['not', 'a', 'dict']))


class ClientLogTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.alice = User.objects.create_user('alice', password='x')
        self.admin = User.objects.create_user('clientlog_admin', password='x', is_staff=True)

    def as_user(self, user=None):
        client = APIClient()
        if user:
            client.force_authenticate(user)
        return client

    def post(self, client, payload):
        return client.post(REPORT, data=json.dumps(payload), content_type='application/json')

    def test_anonymous_and_authenticated_reports_are_accepted_and_deduplicated(self):
        self.assertEqual(self.post(self.as_user(), report()).status_code, 204)
        self.assertEqual(self.post(self.as_user(self.alice), report(message='boom 43')).status_code, 204)
        self.assertEqual(ClientErrorGroup.objects.count(), 1)
        group = ClientErrorGroup.objects.get()
        self.assertEqual(group.count, 2)
        self.assertLessEqual(group.first_seen, group.last_seen)
        self.assertEqual(sorted(ClientErrorOccurrence.objects.values_list('username', flat=True)), ['', 'alice'])

    def test_user_agent_bundle_and_trainer_tag_are_stored(self):
        client = self.as_user(self.alice)
        client.post(REPORT, data=json.dumps(report(trainer_username='coach')), content_type='application/json', HTTP_USER_AGENT='Test/1.0')
        group = ClientErrorGroup.objects.get()
        self.assertEqual(group.user_agent, 'Test/1.0')
        self.assertEqual(group.bundle_hash, 'AbC123xY')
        occurrence = ClientErrorOccurrence.objects.get()
        self.assertEqual((occurrence.user_id, occurrence.trainer_username), (self.alice.id, 'coach'))

    def test_resolved_group_reopens_when_it_reappears(self):
        self.post(self.as_user(), report())
        group = ClientErrorGroup.objects.get()
        resolve = self.as_user(self.admin).post(f'{LIST}{group.id}/resolve/', {}, format='json')
        self.assertEqual(resolve.status_code, 200)
        group.refresh_from_db()
        self.assertTrue(group.resolved)
        self.assertIsNone(group.reopened_at)

        self.post(self.as_user(), report())
        group.refresh_from_db()
        self.assertFalse(group.resolved)
        self.assertIsNotNone(group.reopened_at)
        self.assertEqual(group.count, 2)

    def test_malformed_and_oversized_bodies_are_rejected_without_storing(self):
        client = self.as_user()
        self.assertEqual(client.post(REPORT, data='{nope', content_type='application/json').status_code, 400)
        self.assertEqual(self.post(client, {'message': ''}).status_code, 400)
        self.assertEqual(self.post(client, report(message='x' * (reports.MAX_BODY_BYTES + 1))).status_code, 413)
        self.assertEqual(ClientErrorGroup.objects.count(), 0)

    def test_long_fields_are_truncated(self):
        self.post(self.as_user(), report(message='m' * 5000, stack='s' * 9000))
        group = ClientErrorGroup.objects.get()
        self.assertEqual(len(group.message), reports.LIMITS['message'])
        self.assertEqual(len(group.stack), reports.LIMITS['stack'])

    def test_reports_are_throttled(self):
        client = self.as_user(self.alice)
        codes = [self.post(client, report(message=f'distinct {i}x')).status_code for i in range(65)]
        self.assertEqual(codes.count(204), 60)
        self.assertEqual(codes[-1], 429)
        self.assertEqual(self.post(self.as_user(self.admin), report()).status_code, 204)

    def test_anonymous_reports_share_one_throttle_bucket(self):
        codes = [self.post(self.as_user(), report(message=f'distinct {i}x')).status_code for i in range(125)]
        self.assertEqual(codes.count(204), 120)
        self.assertEqual(codes[-1], 429)

    def test_group_cap_drops_new_fingerprints_but_known_ones_keep_counting(self):
        self.post(self.as_user(), report())
        original = reports.MAX_GROUPS
        reports.MAX_GROUPS = 1
        try:
            self.post(self.as_user(), report(message='brand new problem'))
            self.post(self.as_user(), report())
        finally:
            reports.MAX_GROUPS = original
        self.assertEqual(ClientErrorGroup.objects.count(), 1)
        self.assertEqual(ClientErrorGroup.objects.get().count, 2)

    def test_list_and_resolve_are_staff_only(self):
        self.post(self.as_user(), report())
        group = ClientErrorGroup.objects.get()
        self.assertIn(self.as_user().get(LIST).status_code, (401, 403))
        self.assertEqual(self.as_user(self.alice).get(LIST).status_code, 403)
        self.assertEqual(self.as_user(self.alice).post(f'{LIST}{group.id}/resolve/', {}, format='json').status_code, 403)
        group.refresh_from_db()
        self.assertFalse(group.resolved)
        self.assertEqual(self.as_user(self.admin).get(LIST).status_code, 200)

    def test_list_orders_by_count_and_reports_users(self):
        for _ in range(3):
            self.post(self.as_user(self.alice), report(message='frequent'))
        self.post(self.as_user(), report(message='rare'))
        body = self.as_user(self.admin).get(LIST).json()
        self.assertEqual([g['message'] for g in body['groups']], ['frequent', 'rare'])
        self.assertEqual(body['groups'][0]['users'][0], {'username': 'alice', 'count': 3, 'viewed_by_trainer': None})
        self.assertEqual(body['groups'][1]['users'][0]['username'], 'anonymous')

    def test_new_since_last_visit_only_clears_when_marked_visited(self):
        self.post(self.as_user(), report())
        admin = self.as_user(self.admin)
        self.assertEqual(admin.get(LIST).json()['new_since_last_visit'], 1)
        self.assertEqual(admin.get(LIST).json()['new_since_last_visit'], 1)
        admin.get(f'{LIST}?mark_visited=1')
        self.assertEqual(admin.get(LIST).json()['new_since_last_visit'], 0)

        self.post(self.as_user(), report(message='second problem'))
        self.assertEqual(admin.get(LIST).json()['new_since_last_visit'], 1)

        group = ClientErrorGroup.objects.get(message='second problem')
        admin.post(f'{LIST}{group.id}/resolve/', {}, format='json')
        admin.get(f'{LIST}?mark_visited=1')
        self.post(self.as_user(), report(message='second problem'))
        body = admin.get(LIST).json()
        self.assertEqual((body['new_since_last_visit'], body['reappeared_since_last_visit']), (0, 1))
        self.assertTrue(body['groups'][0]['reappeared'] or body['groups'][1]['reappeared'])

    def test_retention_prunes_old_occurrences_and_groups_only(self):
        old = timezone.now() - timedelta(days=reports.RETENTION_DAYS + 1)
        reports.record(reports.sanitise(report(message='ancient')), self.alice, '', now=old)
        reports.record(reports.sanitise(report(message='recent')), self.alice, '')
        reports.record(reports.sanitise(report(message='ongoing')), self.alice, '', now=old)
        reports.record(reports.sanitise(report(message='ongoing')), self.alice, '')
        reports.prune()
        self.assertEqual(sorted(ClientErrorGroup.objects.values_list('message', flat=True)), ['ongoing', 'recent'])
        self.assertEqual(ClientErrorOccurrence.objects.filter(group__message='ongoing').count(), 1)

    def test_bundle_alert_fires_when_a_new_bundle_errs_much_faster(self):
        now = timezone.now()
        deploy = now - timedelta(hours=1)
        reports.record(reports.sanitise(report(bundle_hash='OLDHASH', message='a')), self.alice, '', now=deploy - timedelta(hours=3))
        for i in range(6):
            reports.record(reports.sanitise(report(bundle_hash='NEWHASH', message=f'b{i}x')), self.alice, '', now=deploy + timedelta(minutes=i))
        alert = reports.bundle_alert(now)
        self.assertEqual(alert['bundle_hash'], 'NEWHASH')
        self.assertEqual(alert['previous_bundle_hash'], 'OLDHASH')

    def test_bundle_alert_stays_quiet_when_the_old_bundle_was_as_noisy(self):
        now = timezone.now()
        deploy = now - timedelta(hours=1)
        for i in range(30):
            reports.record(reports.sanitise(report(bundle_hash='OLDHASH', message='a')), self.alice, '', now=deploy - timedelta(minutes=10 * i + 1))
        for i in range(6):
            reports.record(reports.sanitise(report(bundle_hash='NEWHASH', message=f'b{i}x')), self.alice, '', now=deploy + timedelta(minutes=i))
        self.assertIsNone(reports.bundle_alert(now))


class ClientLogCommandsTestCase(APITestCase):
    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.alice = User.objects.create_user('alice', password='x')
        self.owner = User.objects.create_user('clientlog_owner', password='x', is_superuser=True, is_staff=True)

    def export(self, *args):
        out = StringIO()
        call_command('export_client_errors', *args, stdout=out)
        return json.loads(out.getvalue())

    def test_export_matches_list_shape_and_only_marks_visited_when_asked(self):
        reports.record(reports.sanitise(report()), self.alice, '')
        body = self.export()
        self.assertEqual(body['new_since_last_visit'], 1)
        self.assertEqual(set(body), {'groups', 'new_since_last_visit', 'reappeared_since_last_visit', 'last_visited', 'bundle_alert'})
        self.assertEqual(self.export()['new_since_last_visit'], 1)
        self.assertEqual(self.export('--mark-visited')['new_since_last_visit'], 1)
        self.assertEqual(self.export()['new_since_last_visit'], 0)

    def test_export_without_a_superuser_or_with_an_unknown_user_fails(self):
        with self.assertRaises(CommandError):
            call_command('export_client_errors', '--user', 'nobody', stdout=StringIO())
        self.owner.delete()
        with self.assertRaises(CommandError):
            call_command('export_client_errors', stdout=StringIO())

    def test_resolve_and_reopen(self):
        reports.record(reports.sanitise(report()), self.alice, '')
        group = ClientErrorGroup.objects.get()
        call_command('resolve_client_error', str(group.id), stdout=StringIO())
        group.refresh_from_db()
        self.assertTrue(group.resolved)
        self.assertIsNotNone(group.resolved_at)
        call_command('resolve_client_error', str(group.id), '--reopen', stdout=StringIO())
        group.refresh_from_db()
        self.assertFalse(group.resolved)
        with self.assertRaises(CommandError):
            call_command('resolve_client_error', '999999', stdout=StringIO())


class ClientEventTestCase(APITestCase):
    URL = '/api/v2/companion/client-events/report/'
    FEED = '/api/v2/companion/client-events/'

    def setUp(self):
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.alice = User.objects.create_user('alice', password='x')
        self.ilia = User.objects.create_user('ilia', password='x')
        self.admin = User.objects.create_user('boss', password='x', is_staff=True)

    def post(self, user, batch):
        client = APIClient()
        client.force_authenticate(user)
        return client.post(self.URL, {'events': batch}, format='json')

    def test_anonymous_cannot_report(self):
        self.assertEqual(APIClient().post(self.URL, {'events': []}, format='json').status_code, 403)

    def test_events_are_stored_with_the_account_and_junk_is_dropped(self):
        response = self.post(self.alice, [
            {'name': 'screen_view', 'path': '/radial', 'props': {'screen': 'radial', 'nested': {'a': 1}, 'Bad Key': 1}},
            {'name': 'Not A Slug'},
            'nope',
        ])
        self.assertEqual(response.status_code, 204)
        event = ClientEvent.objects.get()
        self.assertEqual((event.username, event.name, event.props), ('alice', 'screen_view', {'screen': 'radial'}))

    def test_batch_must_be_an_events_list(self):
        client = APIClient()
        client.force_authenticate(self.alice)
        self.assertEqual(client.post(self.URL, {'events': 'x'}, format='json').status_code, 400)

    def test_feed_hides_excluded_users_and_is_admin_only(self):
        self.post(self.alice, [{'name': 'session_start'}])
        self.post(self.ilia, [{'name': 'session_start'}])
        client = APIClient()
        client.force_authenticate(self.alice)
        self.assertEqual(client.get(self.FEED).status_code, 403)
        client.force_authenticate(self.admin)
        body = client.get(self.FEED, {'exclude_user': 'ILIA'}).json()
        self.assertEqual([e['username'] for e in body['events']], ['alice'])
        self.assertEqual(body['usernames'], ['alice', 'ilia'])

    def test_throttle(self):
        ClientEvent.objects.bulk_create([ClientEvent(created=timezone.now(), name='x', user=self.alice, username='alice')
                                         for _ in range(events.EVENTS_PER_MINUTE)])
        self.assertEqual(self.post(self.alice, [{'name': 'session_start'}]).status_code, 429)

    def test_every_column_filters_the_feed(self):
        self.post(self.alice, [{'name': 'click', 'props': {'entity': 'Start', 'screen': 'radial'}},
                               {'name': 'click', 'props': {'entity': 'Save', 'screen': 'routines'}}])
        self.post(self.ilia, [{'name': 'click', 'props': {'entity': 'Start', 'screen': 'radial'}}])
        for filters, expected in (
            ({'entity': 'Save'}, 1), ({'screen': 'radial'}, 2), ({'user': ['alice']}, 2), ({'name': 'click'}, 3),
            ({'since': timezone.now() + timedelta(hours=1)}, 0), ({'until': timezone.now() + timedelta(hours=1)}, 3),
        ):
            self.assertEqual(len(events.build_feed(**{'only_users': filters.pop('user', ()), **filters})['events']), expected, filters)
        feed = events.build_feed(entity='Save')
        self.assertEqual((feed['events'][0]['entity'], feed['events'][0]['screen']), ('Save', 'routines'))
        self.assertEqual((feed['screens'], feed['entities']), (['radial', 'routines'], ['Save', 'Start']))

    def test_old_weeks_are_archived_to_csv_then_deleted_while_the_last_four_stay(self):
        now = timezone.make_aware(datetime(2026, 10, 14, 12, 0))
        this_week = events.week_start(now)
        for weeks_back in range(0, 6):
            ClientEvent.objects.create(created=this_week - timedelta(weeks=weeks_back) + timedelta(hours=5), name='click',
                                       user=self.alice, username='alice', props={'entity': 'Start'})
        with tempfile.TemporaryDirectory() as directory:
            done = events.archive_old_weeks(now=now, directory=directory)
            self.assertEqual(sorted(os.listdir(directory)), ['events-2026-W37.csv', 'events-2026-W38.csv'])
            with open(os.path.join(directory, 'events-2026-W38.csv'), newline='', encoding='utf-8') as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([(r['username'], r['name'], json.loads(r['props'])) for r in rows], [('alice', 'click', {'entity': 'Start'})])
        self.assertEqual(sorted(done.values()), [1, 1])
        self.assertEqual(ClientEvent.objects.count(), 4)

    def test_nothing_is_deleted_when_the_archive_cannot_be_written(self):
        ClientEvent.objects.create(created=timezone.now() - timedelta(weeks=9), name='click', user=self.alice, username='alice')
        with tempfile.TemporaryDirectory() as directory:
            blocker = os.path.join(directory, 'not-a-dir')
            open(blocker, 'w').close()
            with self.assertRaises(OSError):
                events.archive_old_weeks(directory=blocker)
        self.assertEqual(ClientEvent.objects.count(), 1)

    def test_export_command_excludes_a_user(self):
        self.post(self.alice, [{'name': 'a_event'}])
        self.post(self.ilia, [{'name': 'a_event'}])
        out = StringIO()
        call_command('export_client_events', '--exclude-user', 'ilia', stdout=out)
        self.assertEqual([e['username'] for e in json.loads(out.getvalue())['events']], ['alice'])


class ServerTimingTests(APITestCase):
    def test_every_response_carries_app_and_db_timing(self):
        response = self.client.get('/api/v2/exercisecategory/')
        self.assertEqual(response.status_code, 200)
        self.assertRegex(response['Server-Timing'], r'^app;dur=[\d.]+, db;dur=[\d.]+;desc="\d+ queries"$')

    def test_a_slow_request_is_logged(self):
        with self.settings(COMPANION_SLOW_REQUEST_MS=0):
            from .timing import ServerTimingMiddleware
            from django.http import HttpResponse
            middleware = ServerTimingMiddleware(lambda request: HttpResponse())
            with self.assertLogs('wger.companion.timing', 'WARNING') as logs:
                middleware(type('Request', (), {'method': 'GET', 'path': '/x/'})())
        self.assertIn('slow request GET /x/ 200', logs.output[0])


class JwtConfigCacheTests(APITestCase):
    def test_the_signing_key_is_parsed_once_per_process(self):
        from allauth.headless.tokens.strategies.jwt import internal

        self.assertIs(internal._get_jwt_config(), internal._get_jwt_config())
