import json
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core import signing
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from config.testing import ApiTest, backups, fake_public_jwk

from . import runs
from .models import Assignment, Submission


class TeacherAssignments(ApiTest):
    def test_a_key_is_needed_first(self):
        ana = self.teacher('ana@school.org', with_key=False)
        r = ana.post('/api/assignments/', {'world': 'networking/home-network-setup'}, format='json')
        self.assertEqual(r.status_code, 409)

    def test_create_copies_the_key_and_makes_a_code(self):
        ana = self.teacher('ana@school.org')
        a = self.assignment(ana, title='Unit 2 lab', class_label='Period 3', due_at='2027-01-15T15:00:00-05:00')
        self.assertRegex(a['code'], r'^[A-HJKMNP-Z2-9]{8}$')
        self.assertEqual((a['world'], a['title'], a['class_label'], a['kid'], a['open'], a['results']),
                         ('networking/home-network-setup', 'Unit 2 lab', 'Period 3', ana.kid, True, 0))
        row = Assignment.objects.get()
        self.assertEqual(row.public_jwk, ana.get('/api/key/').data['public_jwk'])
        self.assertEqual(row.due_at.isoformat(), '2027-01-15T20:00:00+00:00')

    def test_create_refuses_bad_input(self):
        ana = self.teacher('ana@school.org')
        post = lambda **d: ana.post('/api/assignments/', d, format='json').status_code
        for world in ['', 'no-track', '../etc/passwd', 'Networking/Home', 'a/b/c', 'a/b?x=1', 5]:
            self.assertEqual(post(world=world), 400, world)
        self.assertEqual(post(world='networking/x', due_at='tomorrow'), 400)
        self.assertEqual(post(world='networking/x', due_at='2027-01-15T15:00:00'), 400)     # no time zone
        self.assertEqual(post(world='networking/x', title=5), 400)
        self.assertFalse(Assignment.objects.exists())

    def test_list_edit_close_reopen_delete(self):
        ana = self.teacher('ana@school.org')
        a = self.assignment(ana)
        url = '/api/assignments/%d/' % a['id']
        self.assertEqual([x['id'] for x in ana.get('/api/assignments/').data], [a['id']])
        r = ana.patch(url, {'title': 'Renamed', 'class_label': 'P4', 'due_at': None, 'open': False}, format='json')
        self.assertEqual((r.data['title'], r.data['class_label'], r.data['due_at'], r.data['open']), ('Renamed', 'P4', None, False))
        self.assertIsNotNone(r.data['closed_at'])
        self.assertTrue(ana.patch(url, {'open': True}, format='json').data['open'])
        self.assertEqual(ana.patch(url, {'open': 'yes'}, format='json').status_code, 400)
        self.assertEqual(ana.delete(url).status_code, 204)
        self.assertEqual(ana.get(url).status_code, 404)

    def test_a_new_key_does_not_change_old_assignments(self):
        ana = self.teacher('ana@school.org')
        old = self.assignment(ana)
        r = ana.put('/api/key/', {'public_jwk': fake_public_jwk(), **backups()}, format='json')
        self.assertNotEqual(r.data['kid'], old['kid'])
        new = self.assignment(ana)
        self.assertEqual(ana.get('/api/assignments/%d/' % old['id']).data['kid'], old['kid'])
        self.assertEqual(new['kid'], r.data['kid'])
        self.assertEqual(self.anon.get('/api/a/%s/' % old['code']).data['kid'], old['kid'])


class OneTeacherCannotSeeAnother(ApiTest):
    """docs/STEP-2-TEACHERS.md: another teacher's assignment is "not found", on every teacher route."""

    def setUp(self):
        super().setUp()
        self.ana, self.ben = self.teacher('ana@school.org'), self.teacher('ben@school.org')
        self.hers = self.assignment(self.ana, title='Ana period 3')
        opened = self.anon.get('/api/a/%s/' % self.hers['code']).data
        self.assertEqual(self.submit(self.hers['code'], self.sealed(opened)).status_code, 201)

    def test_every_route(self):
        one = '/api/assignments/%d/' % self.hers['id']
        self.assertEqual(self.ben.get('/api/assignments/').data, [])
        self.assertEqual(self.ben.get(one).status_code, 404)
        self.assertEqual(self.ben.patch(one, {'title': 'mine now', 'open': False}, format='json').status_code, 404)
        self.assertEqual(self.ben.delete(one).status_code, 404)
        self.assertEqual(self.ben.get(one + 'submissions/').status_code, 404)
        # nothing of hers changed, and she still sees it all
        row = Assignment.objects.get(pk=self.hers['id'])
        self.assertEqual((row.title, row.is_open, row.submissions.count()), ('Ana period 3', True, 1))
        self.assertEqual(len(self.ana.get(one + 'submissions/').data), 1)
        self.assertEqual(self.ana.get('/api/assignments/').data[0]['results'], 1)

    def test_a_missing_assignment_looks_the_same_as_someone_elses(self):
        theirs = self.ben.get('/api/assignments/%d/' % self.hers['id'])
        missing = self.ben.get('/api/assignments/999999/')
        self.assertEqual((theirs.status_code, theirs.data), (missing.status_code, missing.data))

    def test_lists_do_not_mix(self):
        his = self.assignment(self.ben, title='Ben period 1')
        self.assertEqual([a['id'] for a in self.ana.get('/api/assignments/').data], [self.hers['id']])
        self.assertEqual([a['id'] for a in self.ben.get('/api/assignments/').data], [his['id']])
        self.assertEqual(self.ben.get('/api/assignments/%d/submissions/' % his['id']).data, [])


class Students(ApiTest):
    def setUp(self):
        super().setUp()
        self.ana = self.teacher('ana@school.org')
        self.a = self.assignment(self.ana, title='Unit 2 lab', class_label='Period 3')
        self.url = '/api/a/%s/' % self.a['code']

    def test_open_gives_the_world_the_key_and_a_fresh_run(self):
        one, two = self.anon.get(self.url).data, self.anon.get(self.url.lower()).data
        self.assertEqual(set(one), {'code', 'world', 'title', 'class_label', 'due_at', 'open', 'kid', 'public_jwk', 'run', 'group_mode', 'max_members'})
        self.assertEqual((one['world'], one['title'], one['class_label'], one['open'], one['kid']),
                         ('networking/home-network-setup', 'Unit 2 lab', 'Period 3', True, self.ana.kid))
        self.assertNotEqual(one['run'], two['run'])
        self.assertNotIn('ana@school.org', json.dumps(one, default=str))            # nothing about the teacher
        self.assertEqual(self.anon.get('/api/a/NOSUCH22/').status_code, 404)

    def test_a_closed_assignment_hands_out_no_key_or_run_and_takes_no_results(self):
        opened = self.anon.get(self.url).data
        self.ana.patch('/api/assignments/%d/' % self.a['id'], {'open': False}, format='json')
        closed = self.anon.get(self.url).data
        self.assertEqual((closed['open'], 'run' in closed, 'public_jwk' in closed), (False, False, False))
        self.assertEqual(self.submit(self.a['code'], self.sealed(opened)).status_code, 409)
        self.assertFalse(Submission.objects.exists())

    def test_submit_stores_the_sealed_file_and_nothing_else(self):
        opened = self.anon.get(self.url).data
        env = self.sealed(opened)
        r = self.submit(self.a['code'], env)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(set(r.json()), {'ok', 'receipt', 'received_at'})
        row = Submission.objects.get()
        self.assertEqual(row.envelope, json.dumps(env))                              # byte for byte
        self.assertEqual({f.name for f in Submission._meta.get_fields()}, {'id', 'assignment', 'team', 'envelope', 'kid', 'run', 'opened_at', 'received_at'})
        self.assertIsNone(row.team)                                                  # one student: no team, nothing readable
        self.assertLessEqual(row.opened_at, row.received_at)
        self.assertLess(row.received_at - row.opened_at, timedelta(seconds=5))
        got = self.ana.get('/api/assignments/%d/submissions/' % self.a['id']).data
        self.assertEqual(len(got), 1)
        self.assertEqual(list(got[0]['envelope'].items()), list(env.items()))        # same fields, same order
        self.assertEqual(got[0]['receipt'], r.json()['receipt'])

    def test_a_name_outside_the_seal_is_refused(self):
        opened = self.anon.get(self.url).data
        for extra in [{'student': 'Sam Rivera'}, {'teamName': 'Blue'}, {'summary': {'score': 9}}, {'practice': True}, {'email': 's@x.org'}]:
            r = self.submit(self.a['code'], self.sealed(opened, **extra))
            self.assertEqual(r.status_code, 400, extra)
        self.assertFalse(Submission.objects.exists())

    def test_submit_refuses_files_that_are_not_results(self):
        opened = self.anon.get(self.url).data
        post = lambda body: self.anon.post(self.url + 'submissions/', body, content_type='application/json').status_code
        self.assertEqual(post('not json'), 400)
        self.assertEqual(post('[1,2,3]'), 400)
        self.assertEqual(post(json.dumps(self.sealed(opened, wyz=2))), 400)
        for gone in ['key', 'iv', 'data', 'kid', 'run', 'lesson']:
            self.assertEqual(post(json.dumps(self.sealed(opened, **{gone: None}))), 400, gone)
        self.assertEqual(post(json.dumps(self.sealed(opened, data=5))), 400)
        self.assertEqual(post(json.dumps(self.sealed(opened, title='x' * 500))), 400)
        self.assertFalse(Submission.objects.exists())

    def test_a_result_sealed_to_another_key_is_refused(self):
        opened = self.anon.get(self.url).data
        self.assertEqual(self.submit(self.a['code'], self.sealed(opened, kid='someone-elses-key')).status_code, 400)

    def test_run_ids_must_be_ones_the_server_handed_out_for_this_assignment(self):
        opened = self.anon.get(self.url).data
        other = self.assignment(self.ana)
        other_run = self.anon.get('/api/a/%s/' % other['code']).data['run']
        forged = signing.dumps({'a': self.a['id'], 'r': 'abcdabcdabcdabcd'}, key='not-the-server-secret', salt=runs.SALT, compress=False)
        tampered = opened['run'][:-2] + ('AA' if not opened['run'].endswith('AA') else 'BB')
        for run in ['made-up', other_run, forged, tampered, 'x' * 400]:
            self.assertEqual(self.submit(self.a['code'], self.sealed(opened, run=run)).status_code, 400, run[:20])
        self.assertFalse(Submission.objects.exists())

    def test_an_old_run_id_expires(self):
        opened = self.anon.get(self.url).data
        with mock.patch('time.time', return_value=timezone.now().timestamp() + 31 * 86400):
            self.assertEqual(self.submit(self.a['code'], self.sealed(opened)).status_code, 400)

    def test_the_same_run_sent_twice_keeps_the_first(self):
        opened = self.anon.get(self.url).data
        first = self.submit(self.a['code'], self.sealed(opened, badge='WYZ-FIRST'))
        second = self.submit(self.a['code'], self.sealed(opened, badge='WYZ-SECOND', data='b3RoZXI='))
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(first.json()['receipt'], second.json()['receipt'])
        self.assertIn('WYZ-FIRST', Submission.objects.get().envelope)

    @override_settings(MAX_ENVELOPE_BYTES=2000, MAX_RESULTS_PER_ASSIGNMENT=2)
    def test_size_and_count_limits(self):
        opened = self.anon.get(self.url).data
        self.assertEqual(self.submit(self.a['code'], self.sealed(opened, data='x' * 3000)).status_code, 413)
        for _ in range(2):
            self.assertEqual(self.submit(self.a['code'], self.sealed(self.anon.get(self.url).data)).status_code, 201)
        self.assertEqual(self.submit(self.a['code'], self.sealed(self.anon.get(self.url).data)).status_code, 409)
        self.assertEqual(Submission.objects.count(), 2)

    def test_a_signed_in_teacher_token_changes_nothing_on_student_routes(self):
        ben = self.teacher('ben@school.org')
        opened = ben.get(self.url).data
        self.assertEqual(self.submit(self.a['code'], self.sealed(opened), client=ben).status_code, 201)
        self.assertEqual(ben.get('/api/assignments/%d/submissions/' % self.a['id']).status_code, 404)

    def test_deleting_an_assignment_deletes_its_results(self):
        opened = self.anon.get(self.url).data
        self.submit(self.a['code'], self.sealed(opened))
        self.ana.delete('/api/assignments/%d/' % self.a['id'])
        self.assertEqual((Assignment.objects.count(), Submission.objects.count()), (0, 0))
        self.assertEqual(self.anon.get(self.url).status_code, 404)


class Purge(ApiTest):
    def test_only_assignments_closed_long_ago_are_deleted(self):
        ana = self.teacher('ana@school.org')
        old, recent, still_open = self.assignment(ana), self.assignment(ana), self.assignment(ana)
        Assignment.objects.filter(pk=old['id']).update(closed_at=timezone.now() - timedelta(days=200))
        Assignment.objects.filter(pk=recent['id']).update(closed_at=timezone.now() - timedelta(days=20))
        out = StringIO()
        call_command('purge_closed', '--dry-run', stdout=out)
        self.assertEqual(Assignment.objects.count(), 3)
        call_command('purge_closed', stdout=out)
        self.assertEqual(set(Assignment.objects.values_list('pk', flat=True)), {recent['id'], still_open['id']})
