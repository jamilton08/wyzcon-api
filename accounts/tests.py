import base64
import hashlib
import json
from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from config.testing import PASSWORD, SITE, ApiTest, backups, fake_public_jwk

from .keys import thumbprint
from .models import Session, TeacherKey, User


class SignupLogin(ApiTest):
    def test_signup_signs_in_and_stores_only_a_password_hash_and_a_token_hash(self):
        r = self.anon.post('/api/auth/signup/', {'email': ' Ana@School.org ', 'password': PASSWORD, 'name': 'Ana'}, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data['user'], {'email': 'ana@school.org', 'name': 'Ana', 'kid': None})
        user = User.objects.get()
        self.assertNotIn(PASSWORD, user.password)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertNotEqual(Session.objects.get().token_hash, r.data['token'])

    def test_signup_refuses_bad_input(self):
        post = lambda **d: self.anon.post('/api/auth/signup/', d, format='json')
        self.assertEqual(post(email='not-an-email', password=PASSWORD).status_code, 400)
        self.assertEqual(post(email='a@b.org', password='short').status_code, 400)
        self.assertEqual(post(email='a@b.org', password='1234567890123').status_code, 400)
        self.assertEqual(post(email='a@b.org').status_code, 400)
        self.assertEqual(post(email='a@b.org', password=PASSWORD).status_code, 201)
        self.assertEqual(post(email='A@B.org', password=PASSWORD).status_code, 400)   # same account, different capitals
        self.assertEqual(User.objects.count(), 1)

    @override_settings(SIGNUP_INVITE_CODE='walk-in')
    def test_invite_code_is_required_when_set(self):
        post = lambda **d: self.anon.post('/api/auth/signup/', {'email': 'a@b.org', 'password': PASSWORD, **d}, format='json')
        self.assertEqual(post().status_code, 403)
        self.assertEqual(post(invite='guess').status_code, 403)
        self.assertEqual(post(invite='walk-in').status_code, 201)

    def test_login_logout(self):
        self.teacher('ana@school.org', with_key=False)
        wrong = self.anon.post('/api/auth/login/', {'email': 'ana@school.org', 'password': 'not the password'}, format='json')
        nobody = self.anon.post('/api/auth/login/', {'email': 'ghost@school.org', 'password': PASSWORD}, format='json')
        self.assertEqual((wrong.status_code, nobody.status_code), (401, 401))
        self.assertEqual(wrong.data, nobody.data)                                      # no hint about which accounts exist
        r = self.anon.post('/api/auth/login/', {'email': 'ANA@school.org', 'password': PASSWORD}, format='json')
        self.assertEqual(r.status_code, 200)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + r.data['token'])
        self.assertEqual(client.get('/api/auth/me/').status_code, 200)
        self.assertEqual(client.post('/api/auth/logout/').status_code, 204)
        self.assertEqual(client.get('/api/auth/me/').status_code, 401)

    def test_teacher_routes_need_a_sign_in(self):
        for method, url in [('get', '/api/auth/me/'), ('post', '/api/auth/logout/'), ('get', '/api/key/'), ('put', '/api/key/'),
                            ('get', '/api/assignments/'), ('post', '/api/assignments/'), ('get', '/api/assignments/1/'),
                            ('patch', '/api/assignments/1/'), ('delete', '/api/assignments/1/'), ('get', '/api/assignments/1/submissions/')]:
            self.assertEqual(getattr(self.anon, method)(url).status_code, 401, url)
        junk = APIClient()
        junk.credentials(HTTP_AUTHORIZATION='Bearer made-up-token')
        self.assertEqual(junk.get('/api/auth/me/').status_code, 401)

    def test_a_sign_in_expires(self):
        ana = self.teacher('ana@school.org', with_key=False)
        Session.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(ana.get('/api/auth/me/').status_code, 401)

    def test_login_is_rate_limited(self):
        codes = [self.anon.post('/api/auth/login/', {'email': 'a@b.org', 'password': 'x'}, format='json').status_code for _ in range(31)]
        self.assertEqual(codes[:30], [401] * 30)
        self.assertEqual(codes[30], 429)

    def test_delete_account_needs_the_password_and_removes_everything(self):
        ana = self.teacher('ana@school.org')
        opened = self.anon.get('/api/a/%s/' % self.assignment(ana)['code']).data
        self.assertEqual(self.submit(opened['code'], self.sealed(opened)).status_code, 201)
        self.assertEqual(ana.delete('/api/auth/me/', {'password': 'wrong'}, format='json').status_code, 403)
        self.assertEqual(ana.delete('/api/auth/me/', {'password': PASSWORD}, format='json').status_code, 204)
        from assignments.models import Assignment, Submission
        self.assertEqual((User.objects.count(), TeacherKey.objects.count(), Assignment.objects.count(), Submission.objects.count(), Session.objects.count()), (0, 0, 0, 0, 0))


class Keys(ApiTest):
    def test_no_key_at_first(self):
        ana = self.teacher('ana@school.org', with_key=False)
        self.assertEqual(ana.get('/api/key/').data, {'kid': None})

    def test_put_computes_the_key_id_and_keeps_the_backups_as_sent(self):
        ana = self.teacher('ana@school.org', with_key=False)
        jwk = fake_public_jwk()
        r = ana.put('/api/key/', {'public_jwk': {**jwk, 'kid': 'client-says-so', 'use': 'enc'}, **backups()}, format='json')
        self.assertEqual(r.status_code, 200)
        canonical = json.dumps({'e': jwk['e'], 'kty': 'RSA', 'n': jwk['n']}, separators=(',', ':'))
        expected = base64.urlsafe_b64encode(hashlib.sha256(canonical.encode()).digest()).rstrip(b'=').decode()
        self.assertEqual(r.data['kid'], expected)
        self.assertEqual(thumbprint(jwk), expected)
        got = ana.get('/api/key/').data
        self.assertEqual(got['public_jwk'], jwk)                                       # extra members dropped
        self.assertEqual((got['backup_passphrase'], got['backup_recovery']), (backups()['backup_passphrase'], backups()['backup_recovery']))
        self.assertEqual(ana.get('/api/auth/me/').data['kid'], expected)

    def test_a_private_key_is_never_accepted(self):
        ana = self.teacher('ana@school.org', with_key=False)
        private = {**fake_public_jwk(), 'd': 'c2VjcmV0', 'p': 'cA', 'q': 'cQ'}
        r = ana.put('/api/key/', {'public_jwk': private, **backups()}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('private key', r.data['detail'])
        r = ana.put('/api/key/', {'public_jwk': fake_public_jwk(), 'backup_passphrase': json.dumps(private), 'backup_recovery': 'x'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(TeacherKey.objects.exists())

    def test_put_refuses_bad_keys_and_missing_backups(self):
        ana = self.teacher('ana@school.org', with_key=False)
        put = lambda **d: ana.put('/api/key/', d, format='json').status_code
        self.assertEqual(put(public_jwk=fake_public_jwk(1024), **backups()), 400)
        self.assertEqual(put(public_jwk={'kty': 'EC', 'x': 'eA', 'y': 'eQ'}, **backups()), 400)
        self.assertEqual(put(public_jwk='nope', **backups()), 400)
        self.assertEqual(put(public_jwk=fake_public_jwk()), 400)
        self.assertEqual(put(public_jwk=fake_public_jwk(), backup_passphrase='x' * 20000, backup_recovery='y'), 400)
        self.assertFalse(TeacherKey.objects.exists())

    def test_one_teacher_cannot_read_anothers_key_backups(self):
        ana, ben = self.teacher('ana@school.org'), self.teacher('ben@school.org')
        self.assertNotEqual(ana.get('/api/key/').data['kid'], ben.get('/api/key/').data['kid'])
        self.assertEqual(TeacherKey.objects.count(), 2)


class Gate(ApiTest):
    def test_only_the_site_may_call_from_a_browser(self):
        body = {'email': 'a@b.org', 'password': PASSWORD}
        r = self.anon.post('/api/auth/signup/', body, format='json', HTTP_ORIGIN='https://evil.example')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(User.objects.exists())
        r = self.anon.post('/api/auth/signup/', body, format='json', HTTP_ORIGIN=SITE)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r['Access-Control-Allow-Origin'], SITE)
        r = self.anon.get('/api/health/', HTTP_ORIGIN='https://evil.example')
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('Access-Control-Allow-Origin', r)

    def test_preflight_allows_the_sign_in_header_for_the_site(self):
        r = self.anon.options('/api/assignments/', HTTP_ORIGIN=SITE, HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST', HTTP_ACCESS_CONTROL_REQUEST_HEADERS='authorization,content-type')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Access-Control-Allow-Origin'], SITE)
        self.assertIn('authorization', r['Access-Control-Allow-Headers'].lower())

    def test_unknown_addresses_answer_in_json(self):
        r = self.anon.get('/api/nothing-here/')
        self.assertEqual((r.status_code, r['Content-Type']), (404, 'application/json'))


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', MAIL_READY=True, SITE_URL=SITE)
class PasswordReset(ApiTest):
    NEW = 'a brand new password 77'

    def link(self):
        import re
        from django.core import mail
        body = mail.outbox[-1].body
        m = re.search(r'%s/teach/reset#uid=([\w-]+)&token=([\w-]+)' % re.escape(SITE), body)
        self.assertIsNotNone(m, body)
        return {'uid': m.group(1), 'token': m.group(2)}

    def forgot(self, email):
        return self.anon.post('/api/auth/password/forgot/', {'email': email}, format='json')

    def test_asking_never_says_whether_an_account_exists(self):
        from django.core import mail
        self.teacher('ana@school.org')
        known, unknown = self.forgot('ANA@school.org'), self.forgot('ghost@school.org')
        self.assertEqual((known.status_code, known.data), (unknown.status_code, unknown.data))
        self.assertEqual([m.to for m in mail.outbox], [['ana@school.org']])
        self.assertIn('does not change your grading passphrase', mail.outbox[0].body)

    def test_reset_changes_the_password_ends_sign_ins_and_leaves_the_key_alone(self):
        ana = self.teacher('ana@school.org')
        key_before = ana.get('/api/key/').data
        a = self.assignment(ana)
        self.forgot('ana@school.org')
        r = self.anon.post('/api/auth/password/reset/', {**self.link(), 'password': self.NEW}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(ana.get('/api/auth/me/').status_code, 401)                  # the old sign-in is over
        login = lambda pw: self.anon.post('/api/auth/login/', {'email': 'ana@school.org', 'password': pw}, format='json')
        self.assertEqual(login(PASSWORD).status_code, 401)
        r = login(self.NEW)
        self.assertEqual(r.status_code, 200)
        again = APIClient()
        again.credentials(HTTP_AUTHORIZATION='Bearer ' + r.data['token'])
        self.assertEqual(again.get('/api/key/').data, key_before)                    # same key, same locked backups
        self.assertEqual([x['id'] for x in again.get('/api/assignments/').data], [a['id']])

    def test_a_link_works_once_and_for_an_hour(self):
        self.teacher('ana@school.org')
        self.forgot('ana@school.org')
        link = self.link()
        post = lambda **d: self.anon.post('/api/auth/password/reset/', {**link, 'password': self.NEW, **d}, format='json').status_code
        self.assertEqual(post(password='short'), 400)                                # a weak password does not use the link up
        self.assertEqual(post(token='made-up'), 400)
        self.assertEqual(post(uid='zzzz'), 400)
        self.assertEqual(post(), 200)
        self.assertEqual(post(password='yet another password 88'), 400)              # used
        self.forgot('ana@school.org')
        link = self.link()
        from unittest import mock
        from datetime import datetime
        with mock.patch('django.contrib.auth.tokens.PasswordResetTokenGenerator._now', return_value=datetime.now() + timedelta(hours=2)):
            self.assertEqual(post(), 400)                                            # expired

    def test_another_teachers_link_does_not_reset_me(self):
        self.teacher('ana@school.org')
        self.teacher('ben@school.org')
        self.forgot('ben@school.org')
        bens = self.link()
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        anas_uid = urlsafe_base64_encode(force_bytes(User.objects.get(email='ana@school.org').pk))
        r = self.anon.post('/api/auth/password/reset/', {'uid': anas_uid, 'token': bens['token'], 'password': self.NEW}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertTrue(User.objects.get(email='ana@school.org').check_password(PASSWORD))

    @override_settings(MAIL_READY=False)
    def test_without_a_mail_service_it_says_so(self):
        self.assertEqual(self.forgot('ana@school.org').status_code, 503)

    def test_asking_is_rate_limited(self):
        codes = [self.forgot('a@b.org').status_code for _ in range(9)]
        self.assertEqual((codes[:8], codes[8]), ([200] * 8, 429))
