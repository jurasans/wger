# -*- coding: utf-8 -*-

# wger-companion S-2 - audit_duplicate_measurements: dry-run safety, exact survivor, backup/restore, idempotence.
import json
import tempfile
from datetime import datetime, timezone as dt_tz
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from wger.core.models import Language
from wger.measurements.models import Category, Measurement
from wger.measurements.models.measurement import MeasurementSource


def at(day, hour=12):
    return datetime(2026, 1, day, hour, tzinfo=dt_tz.utc)


class AuditDuplicateMeasurementsTest(TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp()
        Language.objects.get_or_create(id=2, defaults={'short_name': 'en', 'full_name': 'English'})
        self.alice = User.objects.create_user('alice', password='x')
        self.bob = User.objects.create_user('bob', password='x')
        self.a_cat = Category.objects.create(user=self.alice, name='Chest', unit='cm')
        self.b_cat = Category.objects.create(user=self.bob, name='Chest', unit='cm')
        self.dup_old = Measurement.objects.create(category=self.a_cat, date=at(5, 8), value=Decimal('90'))
        self.dup_new = Measurement.objects.create(category=self.a_cat, date=at(5, 9), value=Decimal('91'))
        self.other_day = Measurement.objects.create(category=self.a_cat, date=at(6), value=Decimal('90'))
        self.bob_same_day = Measurement.objects.create(category=self.b_cat, date=at(5), value=Decimal('90'))
        self.sync_a = Measurement.objects.create(
            category=self.a_cat, date=at(7, 0), value=Decimal('1'), source=MeasurementSource.GOOGLE
        )
        self.sync_b = Measurement.objects.create(
            category=self.a_cat, date=at(7, 0), value=Decimal('2'), source=MeasurementSource.GOOGLE
        )

    def run_cmd(self, *args):
        out = StringIO()
        call_command('audit_duplicate_measurements', *args, '--output-dir', self.out, stdout=out)
        return out.getvalue()

    def test_dry_run_changes_nothing_and_writes_csv(self):
        before = Measurement.objects.count()
        output = self.run_cmd()
        self.assertEqual(Measurement.objects.count(), before)
        self.assertIn('1 duplicate group(s), 1 removable row(s)', output)
        self.assertIn('Dry run', output)
        self.assertEqual(len(list(Path(self.out).glob('*.csv'))), 1)
        self.assertEqual(list(Path(self.out).glob('*.json')), [])

    def test_apply_removes_only_the_older_duplicate(self):
        self.run_cmd('--apply')
        remaining = set(Measurement.objects.values_list('pk', flat=True))
        self.assertNotIn(self.dup_old.pk, remaining)
        self.assertEqual(
            remaining,
            {self.dup_new.pk, self.other_day.pk, self.bob_same_day.pk, self.sync_a.pk, self.sync_b.pk},
        )

    def test_cross_account_is_reported_but_never_deleted(self):
        output = self.run_cmd('--apply')
        self.assertIn('Cross-account matches (read-only, never deleted): 1', output)
        self.assertTrue(Measurement.objects.filter(pk=self.bob_same_day.pk).exists())

    def test_backup_restores_the_deleted_row(self):
        self.run_cmd('--apply')
        backup = next(Path(self.out).glob('*backup*.json'))
        self.assertEqual([r['id'] for r in json.loads(backup.read_text())], [str(self.dup_old.pk)])
        call_command('audit_duplicate_measurements', '--restore', str(backup), stdout=StringIO())
        restored = Measurement.objects.get(pk=self.dup_old.pk)
        self.assertEqual(restored.value, Decimal('90'))
        self.assertEqual(restored.date, at(5, 8))
        self.assertEqual(restored.category_id, self.a_cat.pk)

    def test_apply_is_idempotent(self):
        self.run_cmd('--apply')
        count = Measurement.objects.count()
        output = self.run_cmd('--apply')
        self.assertIn('Nothing to remove', output)
        self.assertEqual(Measurement.objects.count(), count)
