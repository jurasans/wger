# -*- coding: utf-8 -*-

# wger-companion S-47 - the test data itself. Global rows (exercises,
# ingredients) are seeded once into the baseline snapshot; everything
# user-owned is built per test by clone(), so parallel tests never share a
# writable row. Ids/names mirror the companion's tests/testenv/fixtures.ts.
import datetime
import io
import uuid

from django.contrib.auth.models import Group, Permission, User
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.color import no_style
from django.db import connection, transaction
from django.utils import timezone
from PIL import Image as PILImage

from wger.companion_gym.models import GymEconomyOverride
from wger.companion_ledger.accrual import rebuild_user
from wger.companion_ledger.models import EarnedSession, LedgerEntry
from wger.core.models import Language, License
from wger.exercises.models import Exercise, ExerciseCategory, Muscle, Translation
from wger.gallery.models import Image as GalleryImage
from wger.gym.models import Gym
from wger.manager.models import (
    Day,
    MaxRepetitionsConfig,
    RepetitionsConfig,
    RestConfig,
    RiRConfig,
    Routine,
    SetsConfig,
    Slot,
    SlotEntry,
    WeightConfig,
    WorkoutLog,
    WorkoutSession,
)
from wger.nutrition.models import Ingredient, IngredientWeightUnit
from wger.trophies.models import Trophy, UserTrophy

PULLUPS, DIPS, PLANK = 101, 102, 103
EXERCISES = [
    # id, name, primary muscles, secondary muscles
    (PULLUPS, 'Pull-ups', [12], [1, 13]),
    (DIPS, 'Dips', [5, 4], [2]),
    (PLANK, 'Plank', [6], [14]),
]
LANGUAGE_EN, LANGUAGE_HE = 2, 21
INGREDIENTS = [
    dict(id=9001, name='Banana', language_id=LANGUAGE_EN, energy=89, protein='1.1', carbohydrates='22.8', fat='0.3'),
    dict(id=9002, name='Chicken Breast', language_id=LANGUAGE_EN, code='0123456789012', energy=165, protein='31', carbohydrates='0', fat='3.6'),
    dict(id=9003, name='עגבנייה', language_id=LANGUAGE_HE, energy=18, protein='0.9', carbohydrates='3.9', fat='0.2'),
    # The companion's quick-add placeholder: wger 2.7 refuses ingredient POSTs, so it can't provision these itself.
    dict(id=9101, name='Quick Add', language_id=LANGUAGE_EN, energy=100, protein='0', carbohydrates='0', fat='0'),
    dict(id=9102, name='Quick Add', language_id=LANGUAGE_HE, energy=100, protein='0', carbohydrates='0', fat='0'),
]

REPS, SECONDS = 1, 3
KG = 1

# day name -> slots -> entries (exercise, sets, reps, max reps, weight, rest, unit, weight unit)
ROUTINE_DAYS = [
    ('Mock Day', [
        [(PULLUPS, 3, 8, None, None, 90, REPS, None)],
        [(DIPS, 3, 6, None, 10, 90, REPS, KG)],
        [(PLANK, 2, 5, 10, None, 60, SECONDS, None)],
    ]),
    ('Superset Day', [
        [(PULLUPS, 2, 5, None, None, 60, REPS, None), (DIPS, 2, 5, None, 8, 60, REPS, KG)],
        [(PLANK, 1, 5, None, None, 60, SECONDS, None)],
    ]),
    ('Strip Day', [[((PULLUPS if i % 2 == 0 else DIPS), 1, 8, None, None, 5, REPS, None)] for i in range(8)]),
]

TRAINER_GROUP, MANAGER_GROUP = 'gym_trainer', 'gym_manager'


def seed_globals():
    """Replaces the fixture exercise/ingredient catalogues with the small, fixed set the suites assert on."""
    license = License.objects.order_by('id').first()
    arms = ExerciseCategory.objects.get(name='Arms')
    english = Language.objects.get(pk=LANGUAGE_EN)
    # Idempotent: rows the suites reference are kept (deleting them would cascade through every clone's logs).
    with transaction.atomic():
        Exercise.objects.exclude(id__in=[e[0] for e in EXERCISES]).delete()
        for ex_id, name, primary, secondary in EXERCISES:
            exercise, created = Exercise.objects.get_or_create(id=ex_id, defaults=dict(category=arms, license=license, license_author='testenv'))
            exercise.muscles.set(Muscle.objects.filter(id__in=primary))
            exercise.muscles_secondary.set(Muscle.objects.filter(id__in=secondary))
            if created:
                Translation.objects.create(
                    exercise=exercise, language=english, name=name, description=f'<p>{name} description</p>', license=license, license_author='testenv'
                )
        Ingredient.objects.exclude(id__in=[row['id'] for row in INGREDIENTS]).delete()
        for row in INGREDIENTS:
            Ingredient.objects.update_or_create(id=row['id'], defaults=dict(license=license, license_author='testenv', **row))
        # One serving unit, so the S-168 unit picker has a food to show on.
        IngredientWeightUnit.objects.update_or_create(ingredient_id=9001, name='medium banana', defaults=dict(gram=120))
        with connection.cursor() as cursor:
            for sql in connection.ops.sequence_reset_sql(no_style(), [Exercise, Translation, Ingredient]):
                cursor.execute(sql)


def build_routine(user, today):
    # bulk_create per level: the per-save signals (cache invalidation on every config row) made a routine ~1000
    # queries, and nothing has been cached for a brand-new routine anyway.
    routine = Routine.objects.create(
        user=user,
        name='Mock Test Routine',
        description='Fixture routine for test mode',
        start=today - datetime.timedelta(days=120),
        end=today + datetime.timedelta(days=120),
        fit_in_week=True,
    )
    days = Day.objects.bulk_create(
        Day(routine=routine, order=order, name=name, description='', is_rest=False, type='custom')
        for order, (name, _slots) in enumerate(ROUTINE_DAYS, start=1)
    )
    slot_specs = [(day, order, entries) for day, (_name, slots) in zip(days, ROUTINE_DAYS) for order, entries in enumerate(slots, start=1)]
    slots = Slot.objects.bulk_create(Slot(day=day, order=order, comment='') for day, order, _entries in slot_specs)
    entry_specs = [(slot, order, spec) for slot, (_day, _order, entries) in zip(slots, slot_specs) for order, spec in enumerate(entries, start=1)]
    entries = SlotEntry.objects.bulk_create(
        SlotEntry(slot=slot, order=order, exercise_id=spec[0], type='normal', comment='', repetition_unit_id=spec[6], weight_unit_id=spec[7])
        for slot, order, spec in entry_specs
    )
    configs = {model: [] for model in (SetsConfig, RepetitionsConfig, MaxRepetitionsConfig, WeightConfig, RestConfig, RiRConfig)}
    for entry, (_slot, _order, (_exercise, sets, reps, max_reps, weight, rest, _unit, _weight_unit)) in zip(entries, entry_specs):
        for model, value in ((SetsConfig, sets), (RepetitionsConfig, reps), (MaxRepetitionsConfig, max_reps), (WeightConfig, weight), (RestConfig, rest), (RiRConfig, 2)):
            if value is not None:
                configs[model].append(model(slot_entry=entry, iteration=1, value=value, operation='r', step='na', repeat=False))
    for model, rows in configs.items():
        model.objects.bulk_create(rows)
    return {
        'id': routine.id,
        'days': [
            {
                'id': day.id,
                'name': day.name,
                'slots': [
                    {'id': slot.id, 'entries': [{'id': e.id, 'exercise': e.exercise_id} for e in entries if e.slot_id == slot.id]}
                    for slot in slots
                    if slot.day_id == day.id
                ],
            }
            for day in days
        ],
    }


def _aware(day, hour, minute=0):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)))


def add_session(user, routine, day_id, date, *, start=(8, 0), end=(9, 0), logs=()):
    session = WorkoutSession.objects.create(
        user=user,
        routine_id=routine,
        day_id=day_id,
        datetime_start=_aware(date, *start),
        datetime_end=_aware(date, *end) if end else None,
        impression='2',
    )
    WorkoutLog.objects.bulk_create(
        WorkoutLog(
            user=user,
            session=session,
            routine_id=routine,
            date=_aware(date, start[0], min(59, start[1] + i)),
            repetitions_unit_id=REPS,
            **log,
        )
        for i, log in enumerate(logs)
    )
    return session


def add_demo_history(user, routine, today):
    """Anton's history: a session every other day for three weeks, alternating Mock/Superset Day, with a slow
    progression so PRs, streaks and recovery all have something real to read."""
    mock_day, superset_day = routine['days'][0], routine['days'][1]
    for n, days_ago in enumerate(range(20, 0, -2)):
        day = mock_day if n % 2 == 0 else superset_day
        logs = []
        for slot in day['slots']:
            for entry in slot['entries']:
                for _ in range(2):
                    logs.append(
                        {
                            'exercise_id': entry['exercise'],
                            'slot_entry_id': entry['id'],
                            'repetitions': 5 + n // 3,
                            'weight': (8 + n) if entry['exercise'] == DIPS else None,
                            'weight_unit_id': KG if entry['exercise'] == DIPS else None,
                            'rir': 2,
                        }
                    )
        add_session(user, routine['id'], day['id'], today - datetime.timedelta(days=days_ago), logs=logs)
    LedgerEntry.objects.create(id=uuid.uuid4(), user=user, kind='purchase', item_key='supporter_star', cost_copper=5000)
    # The sessions above are bulk-built, so no signal accrued them; price them the way the production backfill does.
    rebuild_user(user)


def _make_user(username, first, last, gym, *, groups=(), direct_perms=()):
    user = User.objects.create_user(username=username, email=f'{username}@testenv.invalid', password=username, first_name=first, last_name=last)
    user.userprofile.gym = gym
    user.userprofile.save()
    for name in groups:
        user.groups.add(Group.objects.get(name=name))
    for codename in direct_perms:
        user.user_permissions.add(Permission.objects.get(codename=codename, content_type__app_label='gym'))
    return user


def _handle(user, routine):
    return {'id': user.id, 'username': user.username, 'full_name': user.get_full_name(), 'routine': routine}


# 'admin' is the instance-wide role above manager (S-11): a real superuser, who also passes every gym has_perm check.
ROLE_GROUPS = {'admin': (TRAINER_GROUP, MANAGER_GROUP), 'manager': (TRAINER_GROUP, MANAGER_GROUP), 'trainer': (TRAINER_GROUP,), 'member': ()}


def clone(*, profile='anton', role='manager', history='none', members=True, today=None):
    """One isolated copy of the demo world: its own gym, the anton-shaped user (optionally with history) and, for
    trainer flows, the gym's members. Every username carries a fresh suffix, so a clone never collides."""
    today = datetime.date.fromisoformat(today) if today else timezone.localdate()
    suffix = uuid.uuid4().hex[:10]
    gym = Gym.objects.create(name=f'Testenv gym {suffix}')
    # The product defaults are Store-on (coins_spendable) a 5000 copper ticket minimum and a 'notable' finished screen; the suites were written against a Store-off gym, and the tests that
    # need purchases turn it on for their own gym (enableStore), so each clone starts with the Store off, the old 100 copper minimum and the always-on finished screen.
    GymEconomyOverride.objects.create(gym=gym, section='policy', key='coins_spendable', value='false')
    GymEconomyOverride.objects.create(gym=gym, section='shop', key='ticket_price_min', value='100')
    GymEconomyOverride.objects.create(gym=gym, section='policy', key='finished_screen_mode', value='always')
    self_user = _make_user(f'{profile}_{suffix}', 'Anton', 'Demo', gym, groups=ROLE_GROUPS[role])
    if role == 'admin':
        User.objects.filter(pk=self_user.pk).update(is_staff=True, is_superuser=True)
    routine = build_routine(self_user, today)
    if history == 'demo':
        add_demo_history(self_user, routine, today)
    result = {'gym_id': gym.id, 'today': today.isoformat(), 'self': _handle(self_user, routine)}
    if members:
        amy = _make_user(f'amy_{suffix}', 'Amy', 'Trainee', gym)
        amy_routine = build_routine(amy, today)
        add_session(amy, amy_routine['id'], amy_routine['days'][0]['id'], today - datetime.timedelta(days=29))
        ben = _make_user(f'ben_{suffix}', 'Ben', 'Trainee', gym)
        # Listed as a member (wger's member list filters on group permissions only) but refused by login-as's
        # has_perm check - the "listed, then refused" case.
        casey = _make_user(f'casey_{suffix}', 'Casey', 'Coach', gym, direct_perms=('gym_trainer',))
        result['members'] = {
            'amy': _handle(amy, amy_routine),
            'ben': _handle(ben, build_routine(ben, today)),
            'casey': _handle(casey, None),
        }
    return result


@transaction.atomic
def clone_from_request(data):
    return clone(
        profile=str(data.get('profile', 'anton')),
        role=str(data.get('role', 'manager')),
        history=str(data.get('history', 'none')),
        members=bool(data.get('members', True)),
        today=data.get('today'),
    )


def arrange_from_request(data):
    """Server-side fixtures the public API can't express: backdated ledger rows, already-earned wger trophies,
    sessions on arbitrary dates/times and gallery photos (jsdom's FormData can't upload through Node's fetch)."""
    user = User.objects.get(pk=data['user_id'])
    created = {'ledger': [], 'trophies': [], 'sessions': [], 'gallery': []}
    earned_copper = int(data.get('earned_copper') or 0)
    if earned_copper > 0:
        # Server-side lifetime earnings (S-100) without having to play sessions: one ended, log-less session
        # carrying exactly this many coins.
        now = timezone.now()
        # bulk_create sends no post_save, so the accrual signal does not wipe this log-less session's coins.
        [credit] = WorkoutSession.objects.bulk_create(
            [WorkoutSession(user=user, datetime_start=now - datetime.timedelta(minutes=30), datetime_end=now, impression='2')]
        )
        EarnedSession.objects.update_or_create(
            session=credit,
            defaults={'user': user, 'session_date': now.date().isoformat(), 'copper': earned_copper, 'lines': [], 'streak_length': 0},
        )
    for row in data.get('ledger', []):
        entry = LedgerEntry.objects.create(
            id=row.get('id') or uuid.uuid4(),
            user=user,
            kind=row['kind'],
            item_key=row['item_key'],
            cost_copper=row.get('cost_copper', 0),
            meta=row.get('meta'),
        )
        if row.get('at'):
            LedgerEntry.objects.filter(pk=entry.pk).update(at=datetime.datetime.fromisoformat(row['at']))
        created['ledger'].append(str(entry.id))
    for row in data.get('trophies', []):
        trophy = UserTrophy.objects.create(
            user=user,
            trophy=Trophy.objects.get(pk=row['trophy_id']),
            progress=100,
        )
        if row.get('earned_at'):
            UserTrophy.objects.filter(pk=trophy.pk).update(earned_at=datetime.datetime.fromisoformat(row['earned_at']))
        created['trophies'].append(trophy.id)
    for row in data.get('gallery', []):
        buffer = io.BytesIO()
        PILImage.new('RGB', (6, 8), (120, 120, 120)).save(buffer, format='JPEG')
        path = default_storage.save(f'gallery/{user.id}/{uuid.uuid4()}.jpg', ContentFile(buffer.getvalue()))
        # bulk_create: the model's own save() re-derives the dimensions from the file and loses them here.
        [image] = GalleryImage.objects.bulk_create(
            [GalleryImage(user=user, date=datetime.date.fromisoformat(row['date']), description=row.get('description', ''), image=path, width=6, height=8)]
        )
        created['gallery'].append(image.id)
    for row in data.get('sessions', []):
        start = datetime.datetime.fromisoformat(row['start'])
        end = datetime.datetime.fromisoformat(row['end']) if row.get('end') else None
        session = WorkoutSession.objects.create(
            user=user,
            routine_id=row.get('routine'),
            day_id=row.get('day'),
            datetime_start=start if timezone.is_aware(start) else timezone.make_aware(start),
            datetime_end=(end if timezone.is_aware(end) else timezone.make_aware(end)) if end else None,
            impression='2',
        )
        earned = row.get('earned')
        if earned:
            EarnedSession.objects.create(
                session=session,
                user=user,
                session_date=start.date().isoformat(),
                copper=earned['copper'],
                lines=earned.get('lines', []),
                streak_length=earned.get('streak_length', 0),
            )
        created['sessions'].append(str(session.id))
    return created
