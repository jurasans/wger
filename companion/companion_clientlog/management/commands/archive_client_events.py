# -*- coding: utf-8 -*-
from django.core.management.base import BaseCommand

from wger.companion_clientlog import events


class Command(BaseCommand):
    help = (
        f'Writes each week of client events older than the {events.KEEP_WEEKS} most recent to a CSV in the archive '
        'directory, then deletes it from the database. The scheduled task does the same every Monday.'
    )

    def handle(self, *args, **options):
        done = events.archive_old_weeks()
        for week, count in done.items():
            self.stdout.write(f'{week}: {count} events archived and deleted')
        if not done:
            self.stdout.write('nothing to archive')
