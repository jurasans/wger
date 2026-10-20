# -*- coding: utf-8 -*-
import json

from django.core.management.base import BaseCommand
from django.utils.dateparse import parse_datetime

from wger.companion_clientlog import events


class Command(BaseCommand):
    help = (
        'Prints recent product-analytics events as JSON, newest first. Each of --user, --exclude-user, --name, --entity, '
        '--screen, --since and --until narrows the list; --user and --exclude-user repeat.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--exclude-user', action='append', default=[])
        parser.add_argument('--user', action='append', default=[])
        parser.add_argument('--name', default=None)
        parser.add_argument('--entity', default=None)
        parser.add_argument('--screen', default=None)
        parser.add_argument('--since', default=None)
        parser.add_argument('--until', default=None)
        parser.add_argument('--limit', type=int, default=200)
        parser.add_argument('--before-id', type=int, default=None)

    def handle(self, *args, **options):
        feed = events.build_feed(
            exclude_users=options['exclude_user'], only_users=options['user'], name=options['name'],
            entity=options['entity'], screen=options['screen'],
            since=parse_datetime(options['since']) if options['since'] else None,
            until=parse_datetime(options['until']) if options['until'] else None,
            limit=options['limit'], before_id=options['before_id'],
        )
        self.stdout.write(json.dumps(feed))
