"""Checking a teacher's public key, and working out its id."""
import base64
import hashlib
import json

PRIVATE_PARTS = ('d', 'p', 'q', 'dp', 'dq', 'qi', 'oth', 'k')
MIN_BITS = 2048


class BadKey(ValueError):
    pass


def _b64url_bytes(text):
    if not isinstance(text, str) or not text:
        raise BadKey('The key is missing a part.')
    try:
        return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))
    except Exception:
        raise BadKey('The key is not in the right form.')


def clean_public_jwk(jwk):
    """Return the public key in the exact form the lesson kit uses, or raise BadKey.

    A private key is refused outright: the server must never hold one.
    """
    if not isinstance(jwk, dict):
        raise BadKey('Send the public key as a JWK object.')
    if any(part in jwk for part in PRIVATE_PARTS):
        raise BadKey('That is a private key. Only the public key is ever sent to the server.')
    if jwk.get('kty') != 'RSA':
        raise BadKey('The key must be an RSA key.')
    n = _b64url_bytes(jwk.get('n'))
    _b64url_bytes(jwk.get('e'))
    if len(n.lstrip(b'\x00')) * 8 < MIN_BITS:
        raise BadKey('The key is too short. It must be at least %d bits.' % MIN_BITS)
    return {'kty': 'RSA', 'n': jwk['n'], 'e': jwk['e'], 'alg': 'RSA-OAEP-256', 'ext': True}


def thumbprint(jwk):
    """The key's id: SHA-256 of its required members in the order RFC 7638 fixes."""
    canonical = json.dumps({'e': jwk['e'], 'kty': 'RSA', 'n': jwk['n']}, separators=(',', ':'), sort_keys=True)
    return base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b'=').decode()
