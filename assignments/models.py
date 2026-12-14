import secrets

from django.conf import settings
from django.db import models

# No I, L, O, 0 or 1: a code is read off a board and typed by students.
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 8


def new_code():
    return ''.join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


class Assignment(models.Model):
    """One world given to one class by one teacher.

    The teacher's public key and its id are copied here when the assignment is made, so a
    teacher who later makes a new key can still open what was sealed to the old one.
    """

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='assignments')
    code = models.CharField(max_length=12, unique=True)
    world = models.CharField(max_length=120)            # "<track>/<world>" from the site's catalog
    title = models.CharField(max_length=160, blank=True)
    class_label = models.CharField(max_length=80, blank=True)
    due_at = models.DateTimeField(null=True, blank=True)
    kid = models.CharField(max_length=64)
    public_jwk = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    # Team worlds. With group_mode off the assignment is one student at a time and nothing readable is kept.
    group_mode = models.BooleanField(default=False)
    max_members = models.PositiveSmallIntegerField(default=4)
    show_leaderboard = models.BooleanField(default=True)   # teams see other teams' names and progress

    class Meta:
        ordering = ['-created_at']

    @property
    def is_open(self):
        return self.closed_at is None


class Submission(models.Model):
    """One student's finished work, exactly as it arrived: sealed.

    This is everything the server writes down for a result. There is no name, no score and
    no log here; those are inside `envelope`, which only the teacher's private key opens.
    """

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name='submissions')
    team = models.ForeignKey('teams.Team', null=True, blank=True, on_delete=models.SET_NULL, related_name='submissions')   # a team's result
    envelope = models.TextField()                       # the sealed file, byte for byte
    kid = models.CharField(max_length=64)               # which key it was sealed to
    run = models.CharField(max_length=32)               # the run id the server handed out
    opened_at = models.DateTimeField()                  # when the server handed out that run id
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['received_at']
        constraints = [models.UniqueConstraint(fields=['assignment', 'run'], name='one_result_per_run')]
