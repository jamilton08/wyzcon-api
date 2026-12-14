import hmac
import logging

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .keys import BadKey, clean_public_jwk, thumbprint
from .models import Session, TeacherKey, User


def bad(message, status=400):
    return Response({'detail': message}, status=status)


def text(data, name, limit=None):
    value = data.get(name) if isinstance(data, dict) else None
    value = value.strip() if isinstance(value, str) else ''
    return value[:limit] if limit else value


def user_json(user):
    key = getattr(user, 'key', None)
    return {'email': user.email, 'name': user.name, 'kid': key.kid if key else None}


class Signup(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = 'signup'

    def post(self, request):
        data = request.data
        invite = settings.SIGNUP_INVITE_CODE
        if invite and not hmac.compare_digest(text(data, 'invite').encode(), invite.encode()):
            return bad('Sign-up needs an invite code while Wyzcon Worlds is new.', 403)
        email = User.objects.normalize(text(data, 'email'))
        password = data.get('password') if isinstance(data.get('password'), str) else ''
        name = text(data, 'name', 120)
        try:
            validate_email(email)
        except ValidationError:
            return bad('Enter a valid email address.')
        try:
            validate_password(password, user=User(email=email, name=name))
        except ValidationError as e:
            return bad(' '.join(e.messages))
        if User.objects.filter(email=email).exists():
            return bad('There is already an account with that email. Sign in instead.')
        user = User.objects.create_user(email, password, name)
        return Response({'token': Session.start(user), 'user': user_json(user)}, status=201)


class Login(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = 'login'

    def post(self, request):
        email = User.objects.normalize(text(request.data, 'email'))
        password = request.data.get('password') if isinstance(request.data, dict) else None
        user = authenticate(request, email=email, password=password) if email and isinstance(password, str) else None
        if not user:
            return bad('That email and password do not match an account.', 401)
        return Response({'token': Session.start(user), 'user': user_json(user)})


class Logout(APIView):
    def post(self, request):
        request.auth.delete()
        return Response(status=204)


class Me(APIView):
    def get(self, request):
        return Response(user_json(request.user))

    def delete(self, request):
        """Delete the account and everything under it: the key backups, assignments and results."""
        password = request.data.get('password') if isinstance(request.data, dict) else None
        if not isinstance(password, str) or not request.user.check_password(password):
            return bad('Enter your password to delete the account.', 403)
        request.user.delete()
        return Response(status=204)


RESET_MAIL = '''Someone asked to reset the password for the Wyzcon Worlds account with this email address.

To choose a new password, open this link within one hour:

%(link)s

Resetting your password does not change your grading passphrase, your recovery code or any results. If you did not ask for this, ignore this email and nothing changes.

Wyzcon Worlds
'''


class ForgotPassword(APIView):
    """POST {email}. Always answers the same way, so it cannot be used to learn who has an account."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = 'reset'

    def post(self, request):
        if not settings.MAIL_READY:
            return bad('Password reset by email is not set up yet. Write to Wyzcon and we will help you.', 503)
        email = User.objects.normalize(text(request.data, 'email'))
        user = User.objects.filter(email=email, is_active=True).first() if email else None
        if user:
            # The uid and token ride after the # so they are never sent to a web server or written in its log.
            link = '%s/teach/reset#uid=%s&token=%s' % (settings.SITE_URL, urlsafe_base64_encode(force_bytes(user.pk)), default_token_generator.make_token(user))
            try:
                send_mail('Reset your Wyzcon Worlds password', RESET_MAIL % {'link': link}, None, [user.email])
            except Exception:
                logging.getLogger(__name__).exception('password reset mail could not be sent')
        return Response({'ok': True})


class ResetPassword(APIView):
    """POST {uid, token, password}. Sets the new password and ends every sign-in. The grading key is not touched."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = 'reset'

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        user = None
        try:
            user = User.objects.filter(pk=int(force_str(urlsafe_base64_decode(text(data, 'uid')))), is_active=True).first()
        except (ValueError, TypeError, OverflowError, UnicodeError):
            user = None
        if not user or not default_token_generator.check_token(user, text(data, 'token')):
            return bad('This reset link has expired or was already used. Ask for a new one.')
        password = data.get('password') if isinstance(data.get('password'), str) else ''
        try:
            validate_password(password, user=user)
        except ValidationError as e:
            return bad(' '.join(e.messages))
        user.set_password(password)
        user.save()
        user.sessions.all().delete()
        return Response({'ok': True})


class Key(APIView):
    def get(self, request):
        key = getattr(request.user, 'key', None)
        if not key:
            return Response({'kid': None})
        return Response({
            'kid': key.kid, 'public_jwk': key.public_jwk, 'updated_at': key.updated_at,
            'backup_passphrase': key.backup_passphrase, 'backup_recovery': key.backup_recovery,
        })

    def put(self, request):
        """Set or replace the grading key. Assignments already made keep the key they were made with."""
        data = request.data if isinstance(request.data, dict) else {}
        try:
            jwk = clean_public_jwk(data.get('public_jwk'))
        except BadKey as e:
            return bad(str(e))
        backups = {}
        for field in ('backup_passphrase', 'backup_recovery'):
            blob = data.get(field)
            if not isinstance(blob, str) or not blob.strip():
                return bad('Send both encrypted backups of the private key: backup_passphrase and backup_recovery.')
            if len(blob.encode()) > settings.MAX_BACKUP_BYTES:
                return bad('A key backup is too large.')
            if '"kty"' in blob:
                return bad('A backup looks like a key that was not encrypted. Encrypt it in the browser first.')
            backups[field] = blob
        key, _ = TeacherKey.objects.update_or_create(user=request.user, defaults={'kid': thumbprint(jwk), 'public_jwk': jwk, **backups})
        return Response({'kid': key.kid, 'public_jwk': key.public_jwk, 'updated_at': key.updated_at})
