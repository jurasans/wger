# -*- coding: utf-8 -*-
from django.core.management.base import BaseCommand

from wger.companion_clientlog import reports


class Command(BaseCommand):
    help = f'Deletes client error reports older than {reports.RETENTION_DAYS} days.'

    def handle(self, *args, **options):
        occurrences, groups = reports.prune()
        self.stdout.write(f'Removed {occurrences} occurrence rows and {groups} group rows')
