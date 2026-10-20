# -*- coding: utf-8 -*-

# wger-companion S-11 - checkers for the badges wger's native trophy types can't express. Most are a single threshold
# over a number read from existing tables, so they share ThresholdChecker.
import datetime
from decimal import Decimal

from django.db.models import Case, DecimalField, F, Sum, Value, When
from django.utils import formats, timezone

from wger.companion_ledger.models import LedgerEntry
from wger.gallery.models import Image as GalleryImage
from wger.manager.models import Routine, SlotEntry, WorkoutLog
from wger.trophies.checkers.base import BaseTrophyChecker
from wger.trophies.models import UserTrophy

KG, LB = 1, 2
LB_TO_KG = Decimal('0.45359237')
PR_TROPHY_NAME = 'Personal Record'
PHOTO_SLOT_PREFIX = 'progress:'
PHOTO_SLOTS = {'front-posed', 'front-relaxed', 'back-posed', 'back-relaxed', 'left', 'right'}


class ThresholdChecker(BaseTrophyChecker):
    """Earned once `get_current_value()` reaches the numeric param named `param`."""

    param = 'count'
    unit = ''

    def validate_params(self) -> bool:
        value = self.params.get(self.param)
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0

    def get_target_value(self):
        return self.params.get(self.param, 0)

    def get_current_value(self):
        raise NotImplementedError

    def check(self) -> bool:
        return self.validate_params() and self.get_current_value() >= self.get_target_value()

    def get_progress(self) -> float:
        if not self.validate_params():
            return 0.0
        return min(float(self.get_current_value()) / float(self.get_target_value()) * 100, 100.0)

    def _format(self, value) -> str:
        number = Decimal(str(value))
        if number != number.to_integral():
            return self.format_number(number)
        return formats.number_format(int(number), decimal_pos=0, use_l10n=True, force_grouping=True)

    def get_progress_display(self) -> str:
        return f'{self._format(self.get_current_value())} / {self._format(self.get_target_value())} {self.unit}'.strip()


class PrCountChecker(ThresholdChecker):
    """Personal records wger has awarded (its repeatable, hidden 'Personal Record' trophy). Params: count."""

    unit = 'PRs'

    def get_current_value(self):
        return UserTrophy.objects.filter(user=self.user, trophy__name=PR_TROPHY_NAME).count()


class SessionVolumeChecker(ThresholdChecker):
    """Heaviest single session: sum of reps x weight over one session's kg/lb logs, in kg. Params: kg."""

    param = 'kg'
    unit = 'kg'

    def get_current_value(self):
        volume = Case(
            When(weight_unit_id=KG, then=F('weight') * F('repetitions')),
            When(weight_unit_id=LB, then=F('weight') * F('repetitions') * Value(LB_TO_KG)),
            default=Value(Decimal('0')),
            output_field=DecimalField(max_digits=24, decimal_places=4),
        )
        best = (
            WorkoutLog.objects.filter(user=self.user, session__isnull=False, weight__gt=0, repetitions__gt=0)
            .values('session')
            .annotate(volume=Sum(volume))
            .order_by('-volume')
            .values_list('volume', flat=True)
            .first()
        )
        return float(best or 0)


class PhotoSlotsChecker(ThresholdChecker):
    """Most distinct progress-photo slots filled on one date (the companion tags a photo's slot in its description)."""

    param = 'slots'
    unit = 'slots'

    def get_current_value(self):
        slots_by_date: dict[datetime.date, set[str]] = {}
        for date, description in GalleryImage.objects.filter(
            user=self.user, description__startswith=PHOTO_SLOT_PREFIX
        ).values_list('date', 'description'):
            slot = description[len(PHOTO_SLOT_PREFIX) :]
            if slot in PHOTO_SLOTS:
                slots_by_date.setdefault(date, set()).add(slot)
        return max((len(slots) for slots in slots_by_date.values()), default=0)


class RoutineAllPrChecker(BaseTrophyChecker):
    """Every exercise of the user's current routine has a personal record. No params."""

    def _routine_exercises(self) -> set[int]:
        today = timezone.localdate()
        routine = (
            Routine.objects.filter(user=self.user, is_template=False, start__lte=today, end__gte=today)
            .order_by('-start', '-created')
            .first()
        )
        if routine is None:
            return set()
        return set(SlotEntry.objects.filter(slot__day__routine=routine).values_list('exercise_id', flat=True))

    def _pr_exercises(self) -> set[int]:
        rows = UserTrophy.objects.filter(user=self.user, trophy__name=PR_TROPHY_NAME).values_list(
            'context_data', flat=True
        )
        return {int(ctx['exercise_id']) for ctx in rows if ctx and ctx.get('exercise_id') is not None}

    def _counts(self) -> tuple[int, int]:
        exercises = self._routine_exercises()
        return len(exercises & self._pr_exercises()), len(exercises)

    def check(self) -> bool:
        done, total = self._counts()
        return total > 0 and done == total

    def get_progress(self) -> float:
        done, total = self._counts()
        return 0.0 if total == 0 else done / total * 100

    def get_target_value(self):
        return self._counts()[1]

    def get_current_value(self):
        return self._counts()[0]

    def get_progress_display(self) -> str:
        done, total = self._counts()
        return f'{done} / {total} exercises'


class LedgerPurchasesChecker(ThresholdChecker):
    """Priced store purchases made (free ticket-definition markers don't count). Params: count."""

    unit = 'purchases'

    def get_current_value(self):
        return LedgerEntry.objects.filter(user=self.user, kind=LedgerEntry.Kind.PURCHASE, cost_copper__gt=0).count()


class LedgerSpendChecker(ThresholdChecker):
    """Lifetime copper spent in the store. Params: copper."""

    param = 'copper'
    unit = 'copper'

    def get_current_value(self):
        total = LedgerEntry.objects.filter(user=self.user, kind=LedgerEntry.Kind.PURCHASE).aggregate(
            total=Sum('cost_copper')
        )['total']
        return int(total or 0)


COMPANION_CHECKERS = {
    'companion_pr_count': PrCountChecker,
    'companion_session_volume': SessionVolumeChecker,
    'companion_photo_slots': PhotoSlotsChecker,
    'companion_routine_all_pr': RoutineAllPrChecker,
    'companion_ledger_purchases': LedgerPurchasesChecker,
    'companion_ledger_spend': LedgerSpendChecker,
}

# Param shape per checker key (native and ours), so the admin screen can render the right input.
CHECKER_PARAMS = {
    'workout_count_based': {'count': 'int'},
    'streak': {'days': 'int'},
    'weekend_warrior': {'weekends': 'int'},
    'volume': {'kg': 'number'},
    'time_based': {'before': 'time', 'after': 'time'},
    'date_based': {'month': 'int', 'day': 'int'},
    'inactivity_return': {'inactive_days': 'int'},
    'companion_pr_count': {'count': 'int'},
    'companion_session_volume': {'kg': 'number'},
    'companion_photo_slots': {'slots': 'int'},
    'companion_routine_all_pr': {},
    'companion_ledger_purchases': {'count': 'int'},
    'companion_ledger_spend': {'copper': 'int'},
}
