# S-100 - prices every user's ended sessions from scratch (oldest first) and stores them as EarnedSession rows. Run once
# when the validated ledger goes live, and again after changing the earn rules or fixing a bug in them.
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from wger.companion_ledger.accrual import rebuild_user


class Command(BaseCommand):
    help = 'Rebuild server-side lifetime earnings from every ended session.'

    def add_arguments(self, parser):
        parser.add_argument('--user', help='username; default every user with a session')

    def handle(self, *args, **options):
        if options['user']:
            users = User.objects.filter(username=options['user'])
        else:
            users = User.objects.filter(workoutsession__isnull=False).distinct()
        for user in users:
            self.stdout.write(f'{user.username}: {rebuild_user(user)} copper')
