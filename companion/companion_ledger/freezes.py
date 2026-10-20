# -*- coding: utf-8 -*-

# S-134 - the coin streak freeze, decided on the server. A freeze is bought like any item (`streak_saver`) and held in
# the ledger. When a session ends and the days since the previous one exceed the streak's grace window, one held
# freeze is consumed automatically to bridge exactly that gap (a ledger CONSUME with `meta.covers` = the session's
# date). Only freezes bought on or before that date qualify, one freeze covers one gap, and the consume's id is derived
# from (user, date) so re-accruing or rebuilding history reaches the same result. Wger's own streak trophies are not
# affected: this only changes the coin streak.
import uuid

from . import earn
from .models import LedgerEntry

KEY = 'streak_saver'
FREEZE_NAMESPACE = uuid.UUID('6f9d1d0e-3b1c-4f0e-9a52-5a1c3b7f2a11')


def _refunded_purchase_ids(user):
    return {
        (meta or {}).get('refund_of')
        for meta in LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.REFUND, item_key=KEY).values_list('meta', flat=True)
    }


def purchases(user):
    """Unrefunded freeze purchases, oldest first."""
    refunded = _refunded_purchase_ids(user)
    return [p for p in LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.PURCHASE, item_key=KEY).order_by('at') if str(p.id) not in refunded]


def consumed(user):
    return list(LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.CONSUME, item_key=KEY))


def held_count(user) -> int:
    return max(0, len(purchases(user)) - len(consumed(user)))


def frozen_dates(user) -> set:
    return {(c.meta or {}).get('covers') for c in consumed(user) if (c.meta or {}).get('covers')}


def _tz(user) -> str:
    return getattr(getattr(user, 'userprofile', None), 'time_zone', '') or ''


def available_on(user, day_iso: str) -> bool:
    """A freeze bought on or before `day_iso` and not yet used."""
    bought = [p for p in purchases(user) if earn.session_date(p.at, _tz(user)) <= day_iso]
    return len(bought) > len(consumed(user))


def bridge_if_needed(user, other_dates, day_iso: str, grace_rest_days: int) -> None:
    """Consumes a freeze for the gap that ends at `day_iso`, if that gap breaks the streak and one is available."""
    previous = earn.previous_date(other_dates, day_iso)
    if previous is None or not earn.gap_breaks_streak(previous, day_iso, grace_rest_days):
        return
    if day_iso in frozen_dates(user) or not available_on(user, day_iso):
        return
    LedgerEntry.objects.get_or_create(
        id=uuid.uuid5(FREEZE_NAMESPACE, f'{user.pk}:{day_iso}'),
        defaults={'user': user, 'kind': LedgerEntry.Kind.CONSUME, 'item_key': KEY, 'cost_copper': 0, 'meta': {'covers': day_iso}},
    )


def release(user, day_iso: str) -> None:
    """A date that no longer has a session gives its freeze back."""
    LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.CONSUME, item_key=KEY, meta__covers=day_iso).delete()
