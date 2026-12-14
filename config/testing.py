"""Shared helpers for the tests."""
import base64
import json
import os

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

SITE = 'https://worlds.example'
PASSWORD = 'correct horse battery staple'


def fake_public_jwk(bits=2048):
    """A public key of the right shape. The server cannot tell a real modulus from random bytes, and need not."""
    n = bytearray(os.urandom(bits // 8))
    n[0] |= 0x80
    return {'kty': 'RSA', 'n': base64.urlsafe_b64encode(bytes(n)).rstrip(b'=').decode(), 'e': 'AQAB', 'alg': 'RSA-OAEP-256', 'ext': True}


def backups():
    return {'backup_passphrase': json.dumps({'v': 1, 'salt': 'c2FsdA', 'iv': 'aXY', 'ct': 'Y2lwaGVy'}), 'backup_recovery': json.dumps({'v': 1, 'salt': 'c2FsdDI', 'iv': 'aXYy', 'ct': 'Y2lwaGVyMg'})}


@override_settings(
    SITE_ORIGINS=[SITE], CORS_ALLOWED_ORIGINS=[SITE], SIGNUP_INVITE_CODE='',
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
)
class ApiTest(TestCase):
    def setUp(self):
        cache.clear()
        self.anon = APIClient()

    def teacher(self, email, with_key=True):
        """Sign a teacher up and return a client signed in as them."""
        r = self.anon.post('/api/auth/signup/', {'email': email, 'password': PASSWORD, 'name': email.split('@')[0]}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + r.data['token'])
        client.token = r.data['token']
        if with_key:
            r = client.put('/api/key/', {'public_jwk': fake_public_jwk(), **backups()}, format='json')
            self.assertEqual(r.status_code, 200, r.content)
            client.kid = r.data['kid']
        return client

    def assignment(self, client, **fields):
        r = client.post('/api/assignments/', {'world': 'networking/home-network-setup', **fields}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        return r.data

    def sealed(self, opened, **changes):
        """A result file shaped like the kit's, for the assignment a student just opened."""
        env = {'wyz': 1, 'kit': '2.1', 'lesson': 'home-network-setup', 'title': 'Set up the Rivera home network',
               'finished': '2027-01-10T15:04:05.000Z', 'badge': 'WYZ-7Q2K', 'kid': opened['kid'], 'run': opened['run'],
               'key': 'd3JhcHBlZA==', 'iv': 'aXZpdml2', 'data': 'c2VhbGVkIHJlc3VsdA=='}
        env.update(changes)
        return {k: v for k, v in env.items() if v is not None}

    def submit(self, code, env, client=None):
        return (client or self.anon).post('/api/a/%s/submissions/' % code, json.dumps(env), content_type='application/json')
