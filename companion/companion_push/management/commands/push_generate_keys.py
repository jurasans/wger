# -*- coding: utf-8 -*-
from django.core.management.base import BaseCommand

from wger.companion_push import webpush


class Command(BaseCommand):
    help = 'Prints a fresh VAPID key pair for COMPANION_VAPID_PRIVATE_KEY (keep it secret) and the public key the browsers see.'

    def handle(self, *args, **options):
        keys = webpush.generate_vapid_keys()
        self.stdout.write(f"COMPANION_VAPID_PRIVATE_KEY={keys['private']}")
        self.stdout.write(f"# public key (derived, not stored): {keys['public']}")
