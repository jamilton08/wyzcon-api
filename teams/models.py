"""Teams: what the server keeps while a team plays an assignment together.

Unlike a one-student result, this is READABLE on the server by design (decided 13 Dec 2026,
docs/STEP-2-TEACHERS.md in the site's repo): members' names, the team's shared state, a
running score and the log. That is how teammates stay in step and how the teacher's live
board updates. The team's final result is still sealed to the teacher.

It does not stay. Teams are deleted with their assignment, and `manage.py purge_closed`
deletes the teams of an assignment TEAM_RETENTION_DAYS after it closes.
"""
import secrets
import uuid

from django.db import models
from django.utils import timezone

from assignments.models import CODE_ALPHABET, Assignment


def make_code():
    s = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(6))
    return s[:3] + '-' + s[3:]


class Team(models.Model):
    OPEN, WORKING, SUBMITTED, CLOSED = 'open', 'working', 'submitted', 'closed'

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name='teams')
    code = models.CharField(max_length=7, unique=True, default=make_code)
    name = models.CharField(max_length=60, blank=True, default='')
    status = models.CharField(max_length=10, default=OPEN)
    state = models.JSONField(null=True, blank=True)          # the world's shared state; last write wins, by version
    state_version = models.PositiveIntegerField(default=0)
    progress = models.JSONField(null=True, blank=True)       # { earned, possible, label } for the board
    phase = models.CharField(max_length=10, blank=True, default='')   # intro | work | end
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(default=timezone.now)
    submitted_at = models.DateTimeField(null=True, blank=True)
    last_activity = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['created_at']

    @property
    def display_name(self):
        return self.name or 'Team ' + self.code

    @property
    def elapsed_seconds(self):
        return max(0, int(((self.submitted_at or timezone.now()) - self.started_at).total_seconds()))

    @property
    def percent(self):
        p = self.progress or {}
        try:
            possible = float(p.get('possible') or 0)
            return round(100 * float(p.get('earned') or 0) / possible, 1) if possible else None
        except (TypeError, ValueError):
            return None


class Member(models.Model):
    """One student in a team. The token is their identity in this team, and only there."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='members')
    name = models.CharField(max_length=60)
    role = models.CharField(max_length=30, blank=True, default='')
    token = models.CharField(max_length=48, unique=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    left_at = models.DateTimeField(null=True, blank=True)
    last_seen = models.DateTimeField(default=timezone.now)
    connections = models.PositiveSmallIntegerField(default=0)
    active_seconds = models.PositiveIntegerField(default=0)
    event_count = models.PositiveIntegerField(default=0)
    rejoins = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['joined_at']

    @classmethod
    def join(cls, team, name, role=''):
        return cls.objects.create(team=team, name=name, role=role, token=secrets.token_urlsafe(24))

    @classmethod
    def by_token(cls, token, code=None):
        if not isinstance(token, str) or not token:
            return None
        qs = cls.objects.select_related('team__assignment').filter(token=token)
        if code is not None:
            qs = qs.filter(team__code=code)
        return qs.first()

    @property
    def online(self):
        return self.connections > 0 and self.left_at is None


class Event(models.Model):
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='events')
    member = models.ForeignKey(Member, null=True, on_delete=models.SET_NULL, related_name='events')
    t = models.FloatField(default=0)                       # seconds on the world's clock
    kind = models.CharField(max_length=40)
    data = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']
