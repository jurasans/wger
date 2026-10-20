# -*- coding: utf-8 -*-

# S-126 - what a user owns, decided on the server. A feature is owned by its own purchase or, for the three legacy
# packs (no longer sold, S-93), by a pack purchase that includes it; a refunded purchase grants nothing. The pack
# membership lives here, as data, so every device and the SPA's offline fallback agree on one definition.
from .catalog import FEATURE_KEYS
from .models import LedgerEntry

LEGACY_PACKS = {
    'metrics_unlock': ('metrics_history_unlock',),
    'stats_unlock': (
        'stats_alltime_unlock',
        'stats_exercise_unlock',
        'stats_sessions_unlock',
        'stats_recovery_unlock',
        'stats_prs_unlock',
        'stats_trophies_unlock',
        'stats_economy_unlock',
    ),
    'routine_tools_unlock': ('routine_create_unlock', 'routine_edit_unlock', 'yaml_import_unlock'),
}


def entitlements_for(user) -> dict:
    """item key -> {via, purchase}: the purchase (and its item key) that grants each owned feature."""
    refunded = {
        (meta or {}).get('refund_of')
        for meta in LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.REFUND).values_list('meta', flat=True)
    }
    owned = {}
    for entry in LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.PURCHASE).order_by('at'):
        if str(entry.id) in refunded:
            continue
        grants = [entry.item_key] if entry.item_key in FEATURE_KEYS else list(LEGACY_PACKS.get(entry.item_key, ()))
        for key in grants:
            # A feature's own purchase is the clearest reason to show; otherwise the first purchase that grants it.
            if key not in owned or entry.item_key == key:
                owned[key] = {'via': entry.item_key, 'purchase': str(entry.id)}
    return owned
