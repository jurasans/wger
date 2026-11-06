# -*- coding: utf-8 -*-

# wger-companion S-141. `notify` is the one entry point other apps call; it never raises into the caller's request, since
# a notification must not be able to fail a purchase or a consume.
import json
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from . import webpush
from .models import KINDS, PushGymSwitch, PushPreference, PushSent, PushSubscription

logger = logging.getLogger(__name__)

GONE_STATUSES = (404, 410)


def vapid_private() -> str:
    return os.environ.get('COMPANION_VAPID_PRIVATE_KEY', '').strip()


def vapid_subject() -> str:
    return os.environ.get('COMPANION_VAPID_SUBJECT', '').strip() or 'mailto:admin@example.com'


def vapid_public() -> str | None:
    private = vapid_private()
    return webpush.public_key_for(private) if private else None


def gym_allows(user) -> bool:
    gym_id = getattr(getattr(user, 'userprofile', None), 'gym_id', None)
    if gym_id is None:
        return True
    row = PushGymSwitch.objects.filter(gym_id=gym_id).first()
    return row.enabled if row else True


def preference_for(user) -> PushPreference:
    row, _ = PushPreference.objects.get_or_create(user=user)
    return row


def in_quiet_hours(pref: PushPreference, user, now: datetime | None = None) -> bool:
    if pref.quiet_start is None or pref.quiet_end is None or pref.quiet_start == pref.quiet_end:
        return False
    zone_name = getattr(getattr(user, 'userprofile', None), 'time_zone', '') or settings.TIME_ZONE
    hour = (now or timezone.now()).astimezone(ZoneInfo(zone_name)).hour
    if pref.quiet_start < pref.quiet_end:
        return pref.quiet_start <= hour < pref.quiet_end
    return hour >= pref.quiet_start or hour < pref.quiet_end


def _deliver(subscription: PushSubscription, payload: bytes) -> bool:
    try:
        response = webpush.send(
            subscription.endpoint, subscription.p256dh, subscription.auth, payload, private_b64u=vapid_private(), subject=vapid_subject()
        )
    except Exception:  # network trouble must not break the caller; the next notification retries naturally
        logger.exception('push delivery failed')
        return False
    if response.status_code in GONE_STATUSES:
        subscription.delete()
        return False
    if response.status_code >= 400:
        logger.warning('push service answered %s', response.status_code)
        return False
    subscription.last_ok_at = timezone.now()
    subscription.save(update_fields=['last_ok_at'])
    return True


def notify(user, kind: str, title: str, body: str, url: str = '/', tag: str | None = None, *, bypass_prefs: bool = False) -> int:
    """Sends to every device of `user` unless the gym switch, the user's switches or quiet hours say otherwise.
    Returns how many devices accepted it. `bypass_prefs` is only for the user's own explicit "send a test"."""
    if kind not in KINDS and not bypass_prefs:
        return 0
    if not vapid_private():
        return 0
    try:
        if not bypass_prefs:
            pref = preference_for(user)
            if not gym_allows(user) or not pref.kinds.get(kind, True) or in_quiet_hours(pref, user):
                return 0
        payload = json.dumps({'title': title, 'body': body, 'url': url, 'tag': tag or kind}).encode('utf-8')
        return sum(1 for sub in PushSubscription.objects.filter(user=user) if _deliver(sub, payload))
    except Exception:
        logger.exception('push notify failed')
        return 0


MESSAGES = {
    'streak_risk': {
        'en': ('Your streak is at risk', 'Train today to keep your {streak}-workout streak going.'),
        'he': ('הרצף שלך בסכנה', 'התאמנו היום כדי לשמור על רצף של {streak} אימונים.'),
    },
    'session_forgotten': {
        'en': ('Did you forget to end your workout?', '{day} has been open for {elapsed}. Tap to finish or end it.'),
        'he': ('שכחת לסיים את האימון?', '{day} פתוח כבר {elapsed}. הקישו כדי לסיים אותו.'),
    },
    'routine_changed': {
        'en': ('Your routine changed', '{author} updated {routine}.'),
        'he': ('התוכנית שלך השתנתה', '{author} עדכן/ה את {routine}.'),
    },
    'session_comment': {
        'en': ('A comment from your trainer', '{author} on your {date} session: {text}'),
        'he': ('הערה מהמאמן שלך', '{author} על האימון מתאריך {date}: {text}'),
    },
    'ticket_redeemed': {
        'en': ('Ticket redeemed', 'Your {item} was marked as redeemed.'),
        'he': ('הכרטיס מומש', 'ה{item} שלך סומן כמומש.'),
    },
}


def _language(user) -> str:
    short = getattr(getattr(getattr(user, 'userprofile', None), 'notification_language', None), 'short_name', '') or ''
    return 'he' if short == 'he' else 'en'


def message_for(user, kind: str, **values) -> tuple[str, str]:
    title, body = MESSAGES[kind][_language(user)]
    return title, body.format(**values)


def notify_later(user, kind: str, title: str, body: str, url: str = '/', tag: str | None = None) -> None:
    """Fire-and-forget after the surrounding transaction commits, so a slow push service never delays the request."""
    import threading

    from django.db import transaction

    def run():
        threading.Thread(target=notify, args=(user, kind, title, body, url, tag), daemon=True).start()

    transaction.on_commit(run)


def claim(user, kind: str, key: str) -> bool:
    """True the first time (user, kind, key) is claimed, so a repeating trigger sends once."""
    _, created = PushSent.objects.get_or_create(user=user, kind=kind, key=key)
    return created
