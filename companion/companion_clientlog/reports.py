# -*- coding: utf-8 -*-

# wger-companion S-136 - turning a raw client report into a de-duplicated group + occurrence. Pure helpers (sanitise,
# fingerprint) are separate from the DB write so they stay easy to test.
import hashlib
import re
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Min
from django.utils import timezone

from .models import ClientErrorGroup, ClientErrorOccurrence

RETENTION_DAYS = 90
MAX_BODY_BYTES = 16 * 1024
# Caps the table against an anonymous caller minting endless distinct messages; known fingerprints keep counting.
MAX_GROUPS = 5000

LIMITS = {'message': 500, 'stack': 4000, 'path': 300, 'user_agent': 300}
LEVELS = ('error', 'warning', 'api')

_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_BUNDLE = re.compile(r'^[A-Za-z0-9_-]{0,40}$')
_FRAME = re.compile(r'(^\s*at\s)|@|\.(?:m?js|tsx?)\b')
_FRAME_POSITION = re.compile(r':\d+(?::\d+)?\)?$')
_ASSET_HASH = re.compile(r'([A-Za-z][\w.-]*?)-[A-Za-z0-9_-]{6,12}(\.m?js)')
_ORIGIN = re.compile(r'https?://[^/\s)]+')
_URL_QUERY = re.compile(r'\?[^\s)\'"]*')
_LONG_HEX = re.compile(r'\b[0-9a-f]{8,}\b')
_DIGITS = re.compile(r'\d+')


def clean_text(value, limit):
    if not isinstance(value, str):
        return ''
    return _CONTROL.sub('', value)[:limit]


def sanitise(data):
    """Returns the cleaned report dict, or None when there is nothing to store."""
    if not isinstance(data, dict):
        return None
    message = clean_text(data.get('message'), LIMITS['message']).strip()
    if not message:
        return None
    bundle = data.get('bundle_hash') if isinstance(data.get('bundle_hash'), str) else ''
    return {
        'level': data.get('level') if data.get('level') in LEVELS else 'error',
        'message': message,
        'stack': clean_text(data.get('stack'), LIMITS['stack']),
        'path': clean_text(data.get('path'), LIMITS['path']),
        'bundle_hash': bundle if _BUNDLE.match(bundle) else '',
        'trainer_username': clean_text(data.get('trainer_username'), 150).strip(),
    }


def normalise_message(message):
    text = _URL_QUERY.sub('', message.lower())
    text = _LONG_HEX.sub('H', text)
    return ' '.join(_DIGITS.sub('N', text).split())


def top_frame(stack):
    for line in re.split(r'\n| \| ', stack or ''):
        if _FRAME.search(line):
            frame = _FRAME_POSITION.sub('', _ORIGIN.sub('', line.strip()))
            return _ASSET_HASH.sub(r'\1-*\2', frame)
    return ''


def fingerprint(level, message, stack):
    """Stable across deploys and users: digits/ids and the bundle's content hash are normalised out and line:col is
    dropped, so the same bug in two builds is one group while a different top frame is another."""
    basis = f'{level}\n{normalise_message(message)}\n{top_frame(stack)}'
    return hashlib.sha256(basis.encode('utf-8')).hexdigest()


def record(report, user, user_agent, now=None):
    """Stores one sanitised report; returns the group, or None when dropped by the group cap."""
    now = now or timezone.now()
    fp = fingerprint(report['level'], report['message'], report['stack'])
    ua = clean_text(user_agent, LIMITS['user_agent'])
    known_user = user if user is not None and user.is_authenticated else None
    with transaction.atomic():
        group = ClientErrorGroup.objects.select_for_update().filter(fingerprint=fp).first()
        if group is None:
            if ClientErrorGroup.objects.count() >= MAX_GROUPS:
                return None
            try:
                with transaction.atomic():
                    group = ClientErrorGroup.objects.create(
                        fingerprint=fp, level=report['level'], message=report['message'], stack=report['stack'],
                        path=report['path'], user_agent=ua, bundle_hash=report['bundle_hash'], count=0,
                        first_seen=now, last_seen=now,
                    )
            except IntegrityError:
                group = ClientErrorGroup.objects.select_for_update().get(fingerprint=fp)
        if group.resolved:
            group.resolved = False
            group.reopened_at = now
        group.count += 1
        group.last_seen = now
        group.path = report['path'] or group.path
        group.user_agent = ua or group.user_agent
        group.bundle_hash = report['bundle_hash'] or group.bundle_hash
        group.save()
        ClientErrorOccurrence.objects.create(
            group=group, created=now, user=known_user, username=known_user.username if known_user else '',
            trainer_username=report['trainer_username'], bundle_hash=report['bundle_hash'], path=report['path'],
        )
    return group


def prune(now=None):
    """Drops occurrences, then groups, whose last activity is older than the retention window."""
    cutoff = (now or timezone.now()) - timedelta(days=RETENTION_DAYS)
    old_occurrences = ClientErrorOccurrence.objects.filter(created__lt=cutoff).delete()[0]
    old_groups = ClientErrorGroup.objects.filter(last_seen__lt=cutoff).delete()[0]
    return old_occurrences, old_groups


BASELINE_HOURS = 6
MIN_ALERT_ERRORS = 5
ALERT_FACTOR = 2
MIN_BASELINE_PER_HOUR = 0.2


def bundle_alert(now=None):
    """The newest bundle (by when it first reported) alerts when, within its first BASELINE_HOURS, it errs at least
    ALERT_FACTOR times as fast as the previous bundle did in the equal window before the new one appeared. Rates are per
    elapsed hour so a deploy that has only just gone out is not drowned by the old bundle's longer run."""
    now = now or timezone.now()
    firsts = list(
        ClientErrorOccurrence.objects.exclude(bundle_hash='')
        .values('bundle_hash')
        .annotate(first=Min('created'))
        .order_by('-first')[:2]
    )
    if len(firsts) < 2:
        return None
    new, old = firsts
    window = timedelta(hours=BASELINE_HOURS)
    if now - new['first'] > timedelta(hours=48):
        return None
    new_count = ClientErrorOccurrence.objects.filter(
        bundle_hash=new['bundle_hash'], created__gte=new['first'], created__lt=new['first'] + window
    ).count()
    old_count = ClientErrorOccurrence.objects.filter(
        bundle_hash=old['bundle_hash'], created__gte=new['first'] - window, created__lt=new['first']
    ).count()
    elapsed_hours = max((min(now, new['first'] + window) - new['first']).total_seconds() / 3600, 1 / 6)
    new_rate = new_count / elapsed_hours
    old_rate = old_count / BASELINE_HOURS
    if new_count >= MIN_ALERT_ERRORS and new_rate >= ALERT_FACTOR * max(old_rate, MIN_BASELINE_PER_HOUR):
        return {
            'bundle_hash': new['bundle_hash'],
            'previous_bundle_hash': old['bundle_hash'],
            'since': new['first'].isoformat(),
            'errors': new_count,
            'per_hour': round(new_rate, 1),
            'previous_per_hour': round(old_rate, 1),
        }
    return None
