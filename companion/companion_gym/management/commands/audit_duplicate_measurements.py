# -*- coding: utf-8 -*-

# wger-companion S-2 - one-off audit/cleanup of pre-dedupe duplicate body measurements, run by hand against the wger DB.
#
# Removable duplicate = same category (so same user) and same local calendar day, user-entered rows only; the row with
# the highest id survives, matching the companion's metricUpsert dedupe (last write wins; measurement ids are UUIDv7, so
# the highest id is the newest). Health-sync rows (source != user, or an external_id) legitimately share a day -- a day
# aggregate plus per-reading components -- and are never touched.
#
# Cross-account matches (same category name/unit/day/value under different users) are only reported: two accounts
# logging the same number is not proof of a duplicate, so no mode ever deletes them.
import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from wger.measurements.models import Category, Measurement
from wger.measurements.models.measurement import MeasurementSource

BACKUP_FIELDS = ('id', 'category_id', 'date', 'value', 'notes', 'source', 'external_id', 'extra_data')


def local_day(moment):
    return timezone.localtime(moment).date()


def find_duplicate_groups():
    rows = (
        Measurement.objects.filter(source=MeasurementSource.USER, external_id__isnull=True)
        .select_related('category__user')
        .order_by('category_id', 'date', 'id')
    )
    groups = defaultdict(list)
    for row in rows:
        groups[(row.category_id, local_day(row.date))].append(row)
    return [
        sorted(group, key=lambda m: str(m.id))
        for _, group in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), kv[0][1]))
        if len(group) > 1
    ]


def find_cross_account_matches():
    buckets = defaultdict(list)
    rows = Measurement.objects.filter(source=MeasurementSource.USER).select_related('category__user')
    for row in rows:
        buckets[(row.category.name.strip().lower(), row.category.unit, local_day(row.date), row.value)].append(row)
    return [
        (key, matched)
        for key, matched in sorted(buckets.items(), key=lambda kv: str(kv[0]))
        if len({m.category.user_id for m in matched}) > 1
    ]


def serialize(row):
    return {f: getattr(row, f) for f in BACKUP_FIELDS}


class Command(BaseCommand):
    help = (
        'Audit (default, read-only) or --apply removal of same-day duplicate measurements; '
        '--restore FILE undoes an apply.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Delete the removable duplicates after writing a JSON backup.')
        parser.add_argument('--restore', metavar='BACKUP_JSON', help='Re-create the rows saved by a previous --apply.')
        parser.add_argument('--output-dir', default='.', help='Where the CSV report / JSON backup go (default: cwd).')

    def handle(self, *args, **options):
        if options['restore']:
            return self.restore(Path(options['restore']))

        out_dir = Path(options['output_dir'])
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        groups = find_duplicate_groups()
        removable = [row for group in groups for row in group[:-1]]

        report = out_dir / f'duplicate-measurements-{stamp}.csv'
        self.write_report(report, groups)
        self.print_report(groups)
        self.print_cross_account()
        self.stdout.write(f'{len(groups)} duplicate group(s), {len(removable)} removable row(s). CSV: {report}')

        if not options['apply']:
            self.stdout.write('Dry run - nothing changed. Re-run with --apply to delete.')
            return
        if not removable:
            self.stdout.write('Nothing to remove.')
            return

        backup = out_dir / f'duplicate-measurements-backup-{stamp}.json'
        backup.write_text(json.dumps([serialize(r) for r in removable], indent=2, default=str), encoding='utf-8')
        with transaction.atomic():
            deleted, _ = Measurement.objects.filter(pk__in=[r.pk for r in removable]).delete()
        self.stdout.write(self.style.SUCCESS(f'Deleted {deleted} row(s). Backup: {backup}'))

    def write_report(self, path, groups):
        with path.open('w', newline='', encoding='utf-8') as fh:
            writer = csv.writer(fh)
            writer.writerow(['user_id', 'username', 'category_id', 'category', 'date', 'id', 'value', 'action'])
            for group in groups:
                for row in group:
                    writer.writerow([
                        row.category.user_id,
                        row.category.user.username,
                        row.category_id,
                        row.category.name,
                        local_day(row.date),
                        row.id,
                        row.value,
                        'keep' if row is group[-1] else 'remove',
                    ])

    def print_report(self, groups):
        for group in groups:
            first = group[0]
            self.stdout.write(f'{first.category.user.username} | {first.category.name} | {local_day(first.date)}')
            for row in group:
                self.stdout.write(f'    {"KEEP  " if row is group[-1] else "REMOVE"} {row.id} value={row.value}')

    def print_cross_account(self):
        matches = find_cross_account_matches()
        self.stdout.write(f'Cross-account matches (read-only, never deleted): {len(matches)}')
        for (name, unit, day, value), rows in matches:
            users = sorted({r.category.user.username for r in rows})
            self.stdout.write(f'    {name} [{unit}] {day} = {value}: {", ".join(users)}')

    def restore(self, path):
        if not path.is_file():
            raise CommandError(f'{path} not found')
        rows = json.loads(path.read_text(encoding='utf-8'))
        restored = 0
        with transaction.atomic():
            for data in rows:
                if Measurement.objects.filter(pk=data['id']).exists():
                    continue
                if not Category.objects.filter(pk=data['category_id']).exists():
                    raise CommandError(f'category {data["category_id"]} for {data["id"]} no longer exists')
                Measurement.objects.create(**data)
                restored += 1
        self.stdout.write(self.style.SUCCESS(f'Restored {restored} row(s).'))
