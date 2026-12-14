import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    def create_user(self, email, password, name=''):
        user = self.model(email=self.normalize(email), name=name.strip())
        user.set_password(password)
        user.save()
        return user

    @staticmethod
    def normalize(email):
        return (email or '').strip().lower()


class User(AbstractBaseUser):
    """A teacher. Students never have accounts."""

    email = models.EmailField(unique=True)
    name = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()
    USERNAME_FIELD = 'email'

    def __str__(self):
        return self.email


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Session(models.Model):
    """One sign-in. The browser holds the token; the server keeps only its hash.

    This is the sign-in, not the grading key. Losing or resetting it loses nothing.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sessions')
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    @classmethod
    def start(cls, user):
        token = secrets.token_urlsafe(32)
        cls.objects.create(user=user, token_hash=hash_token(token), expires_at=timezone.now() + timedelta(days=settings.SESSION_DAYS))
        return token

    @classmethod
    def find(cls, token):
        return cls.objects.select_related('user').filter(token_hash=hash_token(token), expires_at__gt=timezone.now(), user__is_active=True).first()


class TeacherKey(models.Model):
    """A teacher's grading key, as far as the server may know it.

    public_jwk    the public half. Results are sealed to it.
    kid           its id: the SHA-256 thumbprint of the public key (RFC 7638).
    backup_*      the private half, encrypted in the teacher's browser with a key made from the
                  grading passphrase (and a second copy from the recovery code). The server
                  stores these and cannot open them. It never sees the private key itself.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='key')
    kid = models.CharField(max_length=64)
    public_jwk = models.JSONField()
    backup_passphrase = models.TextField()
    backup_recovery = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)
