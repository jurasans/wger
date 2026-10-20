# -*- coding: utf-8 -*-

# wger-companion S-150 - product analytics events. Same shape of helpers as reports.py: sanitise is pure, record writes.
import csv
import json
import os
import re
from datetime import datetime, time, timedelta

from django.conf import settings
from django.utils import timezone

from .models import ClientEvent
from .reports import clean_text

# Weeks kept in the database, the current one included: when week 5 begins, week 1 is archived and deleted.
KEEP_WEEKS = 4
ARCHIVE_COLUMNS = ('id', 'created', 'username', 'trainer_username', 'name', 'props', 'path', 'bundle_hash', 'visit_id')
MAX_BODY_BYTES = 32 * 1024
MAX_BATCH = 50
MAX_PROPS = 12
MAX_PROP_VALUE = 120
EVENTS_PER_MINUTE = 300

_NAME = re.compile(r'^[a-z][a-z0-9_]{1,59}$')
_ID = re.compile(r'^[A-Za-z0-9_-]{0,40}$')


def _prop_value(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return clean_text(value, MAX_PROP_VALUE)
    return None


def sanitise_event(data):
    if not isinstance(data, dict) or not isinstance(data.get('name'), str) or not _NAME.match(data['name']):
        return None
    raw_props = data.get('props') if isinstance(data.get('props'), dict) else {}
    props = {}
    for key, value in list(raw_props.items())[:MAX_PROPS]:
        clean = _prop_value(value)
        if isinstance(key, str) and _NAME.match(key) and (clean is not None or value is None):
            props[key] = clean
    bundle = data.get('bundle_hash') if isinstance(data.get('bundle_hash'), str) else ''
    visit = data.get('visit_id') if isinstance(data.get('visit_id'), str) else ''
    return {
        'name': data['name'],
        'props': props,
        'path': clean_text(data.get('path'), 300),
        'bundle_hash': bundle if _ID.match(bundle) else '',
        'visit_id': visit if _ID.match(visit) else '',
        'trainer_username': clean_text(data.get('trainer_username'), 150).strip(),
    }


def sanitise_batch(data):
    """Returns the cleaned events, or None when the body is not an {events: [...]} object."""
    if not isinstance(data, dict) or not isinstance(data.get('events'), list):
        return None
    cleaned = (sanitise_event(e) for e in data['events'][:MAX_BATCH])
    return [e for e in cleaned if e is not None]


def record_batch(events, user, now=None):
    now = now or timezone.now()
    ClientEvent.objects.bulk_create(
        [ClientEvent(created=now, user=user, username=user.username, **e) for e in events]
    )
    return len(events)


def throttled(user, now):
    return ClientEvent.objects.filter(user=user, created__gte=now - timedelta(minutes=1)).count() >= EVENTS_PER_MINUTE


def archive_dir():
    return getattr(settings, 'COMPANION_EVENTS_ARCHIVE_DIR', '/event-archive')


def week_start(moment):
    """Monday 00:00 (in the current timezone) of the week containing `moment`."""
    local = timezone.localtime(moment)
    monday = local.date() - timedelta(days=local.weekday())
    return timezone.make_aware(datetime.combine(monday, time.min))


def archive_week(start, directory):
    """Writes one week of events to `events-YYYY-Www.csv` and returns the row count. The file is flushed, renamed into
    place and its line count checked before the caller deletes anything, so a failed write can never cost data."""
    end = start + timedelta(days=7)
    rows = list(ClientEvent.objects.filter(created__gte=start, created__lt=end).order_by('id'))
    iso = start.isocalendar()
    target = os.path.join(directory, f'events-{iso[0]}-W{iso[1]:02d}.csv')
    tmp = target + '.tmp'
    with open(tmp, 'w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(ARCHIVE_COLUMNS)
        for e in rows:
            writer.writerow([e.id, e.created.isoformat(), e.username, e.trainer_username, e.name, json.dumps(e.props), e.path, e.bundle_hash, e.visit_id])
        handle.flush()
        os.fsync(handle.fileno())
    with open(tmp, newline='', encoding='utf-8') as check:
        written = sum(1 for _ in csv.reader(check)) - 1
    if written != len(rows):
        os.remove(tmp)
        raise RuntimeError(f'archive of week {start.date()} wrote {written} of {len(rows)} rows')
    os.replace(tmp, target)
    return len(rows)


def archive_old_weeks(now=None, directory=None):
    """Archives, then deletes, every full week older than the KEEP_WEEKS most recent. Returns {week_start: rows}."""
    now = now or timezone.now()
    directory = directory or archive_dir()
    os.makedirs(directory, exist_ok=True)
    cutoff = week_start(now) - timedelta(weeks=KEEP_WEEKS - 1)
    done = {}
    while True:
        oldest = ClientEvent.objects.filter(created__lt=cutoff).order_by('created').first()
        if oldest is None:
            return done
        start = week_start(oldest.created)
        count = archive_week(start, directory)
        ClientEvent.objects.filter(created__gte=start, created__lt=start + timedelta(days=7)).delete()
        done[start.date().isoformat()] = count


def build_feed(exclude_users=(), only_users=(), name=None, entity=None, screen=None, since=None, until=None, limit=200, before_id=None):
    """Newest first, one line per event: time, account, clicked entity, screen. Every column filters; `exclude_users` is
    how the admin hides their own traffic. Usernames compare case-insensitively."""
    queryset = ClientEvent.objects.all()
    for username in exclude_users:
        queryset = queryset.exclude(username__iexact=username)
    if only_users:
        queryset = queryset.filter(username__in=list(only_users))
    if name:
        queryset = queryset.filter(name=name)
    if entity:
        queryset = queryset.filter(props__entity=entity)
    if screen:
        queryset = queryset.filter(props__screen=screen)
    if since:
        queryset = queryset.filter(created__gte=since)
    if until:
        queryset = queryset.filter(created__lt=until)
    if before_id:
        queryset = queryset.filter(id__lt=before_id)
    rows = list(queryset.order_by('-id')[: max(1, min(limit, 500))])
    return {
        'events': [
            {
                'id': e.id,
                'created': e.created.isoformat(),
                'name': e.name,
                'username': e.username or 'anonymous',
                'entity': e.props.get('entity', ''),
                'screen': e.props.get('screen', ''),
                'props': e.props,
                'path': e.path,
                'bundle_hash': e.bundle_hash,
                'visit_id': e.visit_id,
                'trainer_username': e.trainer_username or None,
            }
            for e in rows
        ],
        'names': list(ClientEvent.objects.values_list('name', flat=True).distinct().order_by('name')),
        'usernames': list(ClientEvent.objects.exclude(username='').values_list('username', flat=True).distinct().order_by('username')),
        'screens': sorted({v for v in ClientEvent.objects.values_list('props__screen', flat=True).distinct() if v}),
        'entities': sorted({v for v in ClientEvent.objects.filter(name='click').values_list('props__entity', flat=True).distinct() if v}),
    }
