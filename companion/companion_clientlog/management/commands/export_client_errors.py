# -*- coding: utf-8 -*-
import json

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from wger.companion_clientlog.views import build_list


class Command(BaseCommand):
    help = (
        'Prints the staff client-error list as JSON (same shape as GET /api/v2/companion/client-errors/). '
        'The "visited" marker belongs to --user, default the first superuser, else the first staff or gym-manager account.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--mark-visited', action='store_true')
        parser.add_argument('--user', default=None)

    def handle(self, *args, **options):
        user = self._pick_user(options['user'])
        if user is None:
            raise CommandError('no matching user (pass --user)')
        self.stdout.write(json.dumps(build_list(user, mark_visited=options['mark_visited'])))

    @staticmethod
    def _pick_user(username):
        if username:
            return User.objects.filter(username=username).order_by('id').first()
        # The marker only needs a stable owner: a deployment may have no superuser, so fall back to staff, then to a gym manager.
        for query in (Q(is_superuser=True), Q(is_staff=True), Q(user_permissions__codename='manage_gym') | Q(groups__permissions__codename='manage_gym')):
            user = User.objects.filter(query, is_active=True).distinct().order_by('id').first()
            if user:
                return user
        return None
