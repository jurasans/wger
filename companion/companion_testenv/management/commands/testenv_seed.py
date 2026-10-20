# -*- coding: utf-8 -*-
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import BaseCommand

from wger.companion_testenv.recipe import clone, seed_globals


class Command(BaseCommand):
    help = 'Seeds the S-47 test instance baseline: fixed exercise/ingredient catalogue plus the demo user anton.'

    def handle(self, *args, **options):
        # A reset restores the pre-snapshot database, which lacks migrations (e.g. companion_trophies' seed rows) added since.
        call_command('migrate', interactive=False, verbosity=0)
        seed_globals()
        if not User.objects.filter(username='anton').exists():
            world = clone(history='demo')
            anton = User.objects.get(pk=world['self']['id'])
            anton.username = 'anton'
            anton.set_password('anton')
            anton.save()
        self.stdout.write(f'seeded: {User.objects.count()} users')
