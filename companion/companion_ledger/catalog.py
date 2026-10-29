# -*- coding: utf-8 -*-

# S-100 - what every purchasable thing costs, decided on the server. The SPA's shopCatalog.ts/featureUnlocks.ts show
# the same prices (both read the economy sheet), but a purchase is only accepted at the price computed here, so a
# tampered client cannot buy anything cheaper or buy something that does not exist.
import uuid

from . import freezes
from .models import ItemDefinition, LedgerEntry

FEATURE_KEYS = frozenset(
    {
        'water_unlock',
        'nutrition_unlock',
        'tickets_unlock',
        'photo_compare_unlock',
        'metrics_history_unlock',
        'weight_calories_unlock',
        'stats_alltime_unlock',
        'stats_exercise_unlock',
        'stats_sessions_unlock',
        'stats_recovery_unlock',
        'stats_prs_unlock',
        'stats_trophies_unlock',
        'stats_economy_unlock',
        'routine_create_unlock',
        'routine_edit_unlock',
        'yaml_import_unlock',
    }
)
SUPPORTER_STAR_PRICE = 5000
MAX_WATER_CUPS = 3
TICKET_DEF_PREFIX = 'ticket_def:'
TICKET_DEL_PREFIX = 'ticket_del:'
TICKET_COPY_PREFIX = 'ticket:'


class Rejection(Exception):
    def __init__(self, detail, status_code=400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _owned(user, item_key) -> bool:
    return LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.PURCHASE, item_key=item_key).exists()


def _cup_slot(item_key):
    for slot in range(1, MAX_WATER_CUPS + 1):
        if item_key == f'water_cup_{slot}':
            return slot
    return None


def _latest_personal_price(user, def_id):
    entry = (
        LedgerEntry.objects.filter(user=user, kind=LedgerEntry.Kind.PURCHASE, item_key=f'{TICKET_DEF_PREFIX}{def_id}')
        .order_by('-at')
        .first()
    )
    price = (entry.meta or {}).get('price_copper') if entry else None
    return price if isinstance(price, int) and price > 0 else None


def _gym_ticket_price(user, def_id):
    from wger.companion_gym.models import GymTicketDefinition

    gym_id = getattr(getattr(user, 'userprofile', None), 'gym_id', None)
    try:
        definition = GymTicketDefinition.objects.filter(id=uuid.UUID(def_id), gym_id=gym_id, enabled=True).first()
    except ValueError:
        return None
    return definition.price_copper if definition else None


def price_of(user, item_key, meta, economy) -> int:
    """The exact cost in copper the server charges for `item_key`, or raises Rejection."""
    shop = economy['shop']
    if item_key in FEATURE_KEYS:
        return int(shop[item_key])
    if item_key == freezes.KEY:
        if freezes.held_count(user) >= economy['streak']['saver_max_held']:
            raise Rejection('freeze_cap', 409)
        return int(shop['streak_saver'])
    if item_key == 'supporter_star':
        return SUPPORTER_STAR_PRICE
    slot = _cup_slot(item_key)
    if slot is not None:
        if not _owned(user, 'water_unlock') and economy['policy']['coins_spendable']:
            raise Rejection('cup_needs_water', 409)
        if slot > 1 and not _owned(user, f'water_cup_{slot - 1}'):
            raise Rejection('cup_needs_previous', 409)
        multiplier = {1: 1, 2: shop['water_cup_2_multiplier'], 3: shop['water_cup_3_multiplier']}[slot]
        return int(shop['water_cup_base'] * multiplier)
    if item_key.startswith(TICKET_DEF_PREFIX):
        if not _owned(user, 'tickets_unlock'):
            raise Rejection('feature_locked', 403)
        price = (meta or {}).get('price_copper')
        if not isinstance(price, int) or not shop['ticket_price_min'] <= price <= shop['ticket_price_max']:
            raise Rejection('ticket_price_out_of_range', 400)
        return 0
    if item_key.startswith(TICKET_DEL_PREFIX):
        return 0
    if item_key.startswith(TICKET_COPY_PREFIX):
        def_id = item_key[len(TICKET_COPY_PREFIX) :]
        price = _latest_personal_price(user, def_id)
        if price is None:
            price = _gym_ticket_price(user, def_id)
        if price is None:
            definition = ItemDefinition.objects.filter(id=def_id).first() if _is_uuid(def_id) else None
            price = definition.price_copper if definition else None
        if price is None:
            raise Rejection('unknown_item', 400)
        return int(price)
    raise Rejection('unknown_item', 400)


def _is_uuid(value) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True
