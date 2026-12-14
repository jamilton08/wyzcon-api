from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from .models import Session


class BearerAuthentication(BaseAuthentication):
    """Sign-in by token: `Authorization: Bearer <token>`. No cookies, so no cross-site requests ride along."""

    keyword = 'Bearer'

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != b'bearer':
            return None
        if len(parts) != 2:
            raise AuthenticationFailed('Sign in again.')
        try:
            token = parts[1].decode()
        except UnicodeError:
            raise AuthenticationFailed('Sign in again.')
        session = Session.find(token)
        if not session:
            raise AuthenticationFailed('Sign in again.')
        return session.user, session

    def authenticate_header(self, request):
        return self.keyword
