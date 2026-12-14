from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import Session
from assignments.models import Assignment


class Command(BaseCommand):
    help = 'Delete assignments (and their results) that closed more than RESULTS_RETENTION_DAYS ago, and expired sign-ins.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=settings.RESULTS_RETENTION_DAYS)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, days, dry_run, **options):
        old = Assignment.objects.filter(closed_at__lt=timezone.now() - timedelta(days=days))
        stale = Session.objects.filter(expires_at__lt=timezone.now())
        from teams.models import Team
        teams = Team.objects.filter(assignment__closed_at__lt=timezone.now() - timedelta(days=settings.TEAM_RETENTION_DAYS))
        self.stdout.write('%d closed assignments older than %d days, %d expired sign-ins, %d teams of assignments closed over %d days'
                          % (old.count(), days, stale.count(), teams.count(), settings.TEAM_RETENTION_DAYS))
        if not dry_run:
            teams.delete()          # names, shared state and logs go; the sealed team results stay with the assignment
            old.delete()
            stale.delete()
            self.stdout.write('deleted')
