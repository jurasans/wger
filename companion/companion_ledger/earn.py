# -*- coding: utf-8 -*-

# S-100 - the earn rules, ported from the SPA (src/gamification/{pricing,streak,pr,adherence}.ts and
# utils/sessionCardTime.ts). Pure functions over plain values: no ORM here, so the rules can be tested against the
# SPA's own fixtures. Any change to a rule must be made in both places.
from datetime import date, datetime, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

ASSISTANCE_WEIGHT_UNIT = 8


def _to_number(value) -> float:
    try:
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def session_date(moment: datetime, tz_name: str) -> str:
    """The user's calendar day of the session start, so streak days agree with what the app shows them."""
    try:
        zone = ZoneInfo(tz_name) if tz_name else ZoneInfo('UTC')
    except Exception:
        zone = ZoneInfo('UTC')
    return moment.astimezone(zone).date().isoformat()


def _days_between(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def streak_lengths(session_dates, grace_rest_days: int, frozen=frozenset()) -> list[int]:
    """Running streak length at each distinct session date: gap = days apart - 1, breaks when it exceeds the grace.
    A date in `frozen` (S-134: the session that ended a gap a streak freeze covered) continues the run instead."""
    lengths = []
    current = 0
    previous = None
    for day in sorted(set(session_dates)):
        if previous is None:
            current = 1
        elif day in frozen:
            current += 1
        else:
            current = 1 if _days_between(previous, day) - 1 > grace_rest_days else current + 1
        lengths.append(current)
        previous = day
    return lengths


def streak_at(session_dates, target: str, grace_rest_days: int, frozen=frozenset()) -> int:
    ordered = sorted(set(session_dates))
    return streak_lengths(ordered, grace_rest_days, frozen)[ordered.index(target)]


def previous_date(session_dates, target: str):
    """The latest session date before `target`, or None."""
    earlier = [d for d in set(session_dates) if d < target]
    return max(earlier) if earlier else None


def gap_breaks_streak(previous: str, day: str, grace_rest_days: int) -> bool:
    return _days_between(previous, day) - 1 > grace_rest_days


def active_minutes(start: datetime, end: datetime, activity: list[datetime], idle_cap_minutes: int) -> int:
    """Whole minutes actually trained: any gap between two activity moments longer than the cap only counts the cap."""
    cap = timedelta(minutes=idle_cap_minutes)
    points = sorted([start, *activity, end])
    active = sum((min(b - a, cap) for a, b in zip(points, points[1:])), timedelta())
    return max(0, int(active.total_seconds() // 60))


def set_volume(reps_raw, weight_raw) -> float:
    """One set's volume: reps x weight, zero for a weightless set. The single definition the PR rules, the session
    summaries and the earn engine share."""
    reps, weight = _to_number(reps_raw), _to_number(weight_raw)
    return reps * weight if weight > 0 else 0.0


LB_TO_KG = 0.45359237
ASSIST_LOAD_MIN_REPS = 5  # fewer total reps make an average assistance per rep too easy to game with one light set
RECORD_ORDER = ('weight', 'repsAtWeight', 'reps', 'volume', 'sessionVolume', 'assistLoad')


class _Point(NamedTuple):
    reps: float
    weight: float  # kg for kg and lb; the unit's own scale for bands and degrees, which are only compared with themselves
    family: str
    day: str
    assist: bool


def _point(day, reps, weight, unit) -> _Point:
    raw = _to_number(weight)
    return _Point(
        _to_number(reps),
        raw * LB_TO_KG if raw > 0 and unit == 2 else raw,
        'mass' if unit in (None, 1, 2) else str(unit),
        (day or '')[:10],
        unit == ASSISTANCE_WEIGHT_UNIT,
    )


def _volume(p: _Point) -> float:
    return p.reps * p.weight if p.weight > 0 else 0.0


def _day_totals(points, total) -> list:
    by_day: dict[str, list] = {}
    for p in points:
        by_day.setdefault(p.day, []).append(p)
    return [total(day) for day in by_day.values()]


def _set_kinds(point: _Point, history) -> set:
    """Records one set breaks against everything logged before it. No history at all means none: a first day is a baseline."""
    if not history:
        return set()
    kinds = set()
    weighted = [p for p in history if p.family == point.family and p.weight > 0]
    if point.weight > 0:
        if point.assist:
            beaten = bool(weighted) and point.weight < min(p.weight for p in weighted)
        else:
            beaten = point.weight > max((p.weight for p in weighted), default=0)
        if beaten:
            kinds.add('weight')
        if point.reps > 0 and (not point.assist or weighted):
            as_hard = [p for p in weighted if (p.weight <= point.weight if point.assist else p.weight >= point.weight)]
            if point.reps > max((p.reps for p in as_hard), default=0):
                kinds.add('repsAtWeight')
    if point.reps > max((p.reps for p in history), default=0):
        kinds.add('reps')
    if not point.assist and point.weight > 0 and _volume(point) > max((_volume(p) for p in weighted), default=0):
        kinds.add('volume')
    return kinds


def _session_kinds(session, history) -> set:
    kinds = set()
    for family in {p.family for p in session if p.weight > 0}:
        mine = [p for p in session if p.family == family and p.weight > 0]
        prior = [p for p in history if p.family == family and p.weight > 0]
        if not prior:
            continue
        if mine[0].assist:

            def reps(points):
                return sum(p.reps for p in points)

            def load(points):
                return sum(p.reps * p.weight for p in points) / reps(points)

            prior_loads = [x for x in _day_totals(prior, lambda day: load(day) if reps(day) >= ASSIST_LOAD_MIN_REPS else None) if x is not None]
            if reps(mine) >= ASSIST_LOAD_MIN_REPS and prior_loads and load(mine) < min(prior_loads):
                kinds.add('assistLoad')
        else:
            total = sum(_volume(p) for p in mine)
            if total > max(_day_totals(prior, lambda day: sum(_volume(p) for p in day)), default=0):
                kinds.add('sessionVolume')
    return kinds


def exercise_records(session_sets, history) -> list:
    """Every record an exercise's sets from one session break against its earlier history, in display order. Both
    arguments are (day_iso, reps, weight, weight_unit_id) tuples. Mirrors exerciseRecords in src/gamification/pr.ts."""
    prior = [_point(*entry) for entry in history]
    session = [_point(*entry) for entry in session_sets]
    found = set()
    for point in session:
        found |= _set_kinds(point, prior)
    if prior:
        found |= _session_kinds(session, prior)
    return [kind for kind in RECORD_ORDER if kind in found]


def latest_pr(logs, assistance: bool) -> dict | None:
    """The most recent day that broke a record against all earlier days (days, not sets, so two sets of one session
    never PR against each other; an exercise's first day never counts). logs: (date_iso, reps, weight, weight_unit_id)
    in any order. The value shown is the day's record-breaking set, the heaviest (the lightest assistance) first, then
    the most reps; a day that only set a session total shows its top set."""
    by_day: dict[str, list] = {}
    for log in logs:
        by_day.setdefault(log[0][:10], []).append(log)
    latest = None
    prior: list = []
    for day in sorted(by_day):
        day_logs = by_day[day]
        if prior:
            history = [(d, r, w, u) for d, r, w, u in prior]
            prior_points = [_point(*entry) for entry in history]
            if exercise_records([(d, r, w, u) for d, r, w, u in day_logs], history):
                breakers = [log for log in day_logs if _set_kinds(_point(*log), prior_points)]
                top = None
                for log in breakers or day_logs:
                    if top is None:
                        top = log
                        continue
                    weight_c, weight_t = _to_number(log[2]), _to_number(top[2])
                    if weight_c != weight_t:
                        if (weight_c < weight_t) if assistance else (weight_c > weight_t):
                            top = log
                    elif _to_number(log[1]) > _to_number(top[1]):
                        top = log
                latest = {'date': top[0], 'reps': _to_number(top[1]), 'weight': _to_number(top[2]), 'weight_unit': top[3]}
        prior.extend(day_logs)
    return latest


def pr_exercise_ids(session_logs, history_by_exercise) -> list[int]:
    """Exercises that set a record this session (see exercise_records), each counted once however many it breaks. An
    exercise's first-ever day is never a record.
    session_logs: (exercise_id, reps, weight, weight_unit_id, day_iso); history: {exercise_id: [(day_iso, reps, weight,
    weight_unit_id)]} already restricted to logs strictly before the session started."""
    by_exercise: dict[int, list] = {}
    for exercise_id, reps, weight, unit, day in session_logs:
        by_exercise.setdefault(exercise_id, []).append((day, reps, weight, unit))
    return [exercise_id for exercise_id, sets in by_exercise.items() if exercise_records(sets, history_by_exercise.get(exercise_id) or [])]


def is_fully_adherent(logged_by_entry: dict[int, int], required_by_entry: dict[int, int] | None) -> bool:
    """Every slot entry of the session's day has at least its prescribed number of logs. No day = never adherent."""
    if required_by_entry is None:
        return False
    return all(logged_by_entry.get(entry_id, 0) >= required for entry_id, required in required_by_entry.items())


def price_session(economy, *, set_count: int, pr_count: int, adherent: bool, streak_length: int, minutes: int) -> dict:
    earn = economy['earn']
    lines = [{'key': 'session_complete', 'copper': earn['session_complete']}]
    if set_count > 0:
        lines.append({'key': 'per_logged_set', 'copper': earn['per_logged_set'] * set_count})
    if pr_count > 0:
        lines.append({'key': 'per_pr', 'copper': earn['per_pr'] * pr_count})
    if adherent:
        lines.append({'key': 'full_adherence', 'copper': earn['full_adherence']})
    if streak_length > 0:
        lines.append({'key': 'streak_bonus', 'copper': min(earn['streak_bonus_per_length'] * streak_length, earn['streak_bonus_cap'])})
    if minutes > 0:
        lines.append({'key': 'per_minute', 'copper': earn['per_minute'] * minutes})
    return {'lines': lines, 'total': sum(line['copper'] for line in lines)}
