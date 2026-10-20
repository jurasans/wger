# -*- coding: utf-8 -*-

# S-100 - the economy sheet, server side, and its single source of truth: economy_defaults.json. The server prices
# sessions and purchases from it, and the SPA downloads it (`ledger/economy/`) instead of carrying a build-time copy;
# a gym's GymEconomyOverride rows then win key by key, exactly like the SPA's liveEconomy.
import json
from copy import deepcopy
from pathlib import Path

from wger.companion_gym.models import GymEconomyOverride

DEFAULTS = json.loads((Path(__file__).parent / 'economy_defaults.json').read_text(encoding='utf-8'))

# Allowed values of the enum-like policy keys, for the gym manager's editor.
OPTIONS = {
    'policy': {
        'finished_screen_mode': ['always', 'notable', 'off'],
        'trainer_view_member': ['read_only', 'hidden'],
    },
}


def _parse_like(default, raw):
    """An override is stored as a string; it takes the type of the default it replaces. A value that does not parse
    leaves the default in force rather than breaking pricing."""
    try:
        if isinstance(default, bool):
            return raw == 'true'
        if isinstance(default, (int, float)):
            number = float(raw)
            return int(number) if number.is_integer() else number
    except (TypeError, ValueError):
        return default
    return raw


def effective_economy(gym_id):
    economy = deepcopy(DEFAULTS)
    if not gym_id:
        return economy
    for row in GymEconomyOverride.objects.filter(gym_id=gym_id):
        section = economy.get(row.section)
        if section is not None and row.key in section:
            section[row.key] = _parse_like(section[row.key], row.value)
    return economy


def store_active(economy) -> bool:
    return bool(economy['policy']['coins_spendable'])
