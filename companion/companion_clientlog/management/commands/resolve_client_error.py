# -*- coding: utf-8 -*-
from django.core.management.base import BaseCommand, CommandError

from wger.companion_clientlog.models import ClientErrorGroup
from wger.companion_clientlog.views import set_resolved


class Command(BaseCommand):
    help = 'Marks a client error group resolved, or open again with --reopen.'

    def add_arguments(self, parser):
        parser.add_argument('group_id', type=int)
        parser.add_argument('--reopen', action='store_true')

    def handle(self, *args, **options):
        group = ClientErrorGroup.objects.filter(pk=options['group_id']).first()
        if group is None:
            raise CommandError(f"no client error group {options['group_id']}")
        set_resolved(group, not options['reopen'])
        self.stdout.write(f'group {group.id} {"reopened" if options["reopen"] else "resolved"}')
