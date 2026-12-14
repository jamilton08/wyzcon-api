import json
from datetime import timedelta
from io import StringIO

from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.core.management import call_command
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from assignments.models import Assignment, Submission
from config.asgi import application
from config.testing import SITE, ApiTest

from .models import Event, Member, Team


class TeamHelpers:
    def group_assignment(self, client, **fields):
        return self.assignment(client, group_mode=True, **fields)

    def make(self, code, name, team='', client=None):
        return (client or self.anon).post('/api/teams/', {'assignment': code, 'name': name, 'team': team}, format='json')

    def join(self, team_code, name, token=None):
        body = {'code': team_code, 'name': name}
        if token:
            body['token'] = token
        return self.anon.post('/api/teams/join/', body, format='json')

    def team_env(self, a, team_code, **changes):
        env = {'wyz': 1, 'kit': '2.2', 'lesson': 'manolo-squishy-mafia', 'title': 'Squishy Mafia', 'finished': '2027-01-10T15:04:05.000Z',
               'badge': 'WYZ-TEAM', 'kid': a['kid'], 'team': team_code, 'teamName': 'Blue', 'key': 'd3JhcHBlZA==', 'iv': 'aXZpdml2', 'data': 'c2VhbGVk'}
        env.update(changes)
        return {k: v for k, v in env.items() if v is not None}


class TeamRest(TeamHelpers, ApiTest):
    def setUp(self):
        super().setUp()
        self.ana = self.teacher('ana@school.org')
        self.a = self.group_assignment(self.ana, class_label='Period 3')

    def test_assignment_team_options(self):
        self.assertEqual((self.a['group_mode'], self.a['max_members'], self.a['show_leaderboard']), (True, 4, True))
        opened = self.anon.get('/api/a/%s/' % self.a['code']).data
        self.assertEqual((opened['group_mode'], opened['max_members']), (True, 4))
        url = '/api/assignments/%d/' % self.a['id']
        self.assertEqual(self.ana.patch(url, {'max_members': 3, 'show_leaderboard': False}, format='json').data['max_members'], 3)
        for bad in [{'max_members': 1}, {'max_members': 9}, {'max_members': '3'}, {'group_mode': 'yes'}]:
            self.assertEqual(self.ana.patch(url, bad, format='json').status_code, 400, bad)

    def test_make_and_join_a_team(self):
        r = self.make(self.a['code'], 'Sam Rivera', team='Blue')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertRegex(r.data['team']['code'], r'^[A-Z2-9]{3}-[A-Z2-9]{3}$')
        self.assertEqual((r.data['team']['name'], r.data['member']['name'], r.data['assignment']['teacherKey']['kty'], r.data['assignment']['kid']),
                         ('Blue', 'Sam Rivera', 'RSA', self.a['kid']))
        code, sam = r.data['team']['code'], r.data['token']
        r2 = self.join(code.lower(), 'Tia Ng')
        self.assertEqual((r2.status_code, r2.data['rejoined'], len(r2.data['team']['members'])), (200, False, 2))
        self.assertNotEqual(r2.data['token'], sam)
        self.assertEqual(self.anon.get('/api/teams/%s/?token=%s' % (code, sam)).data['member']['name'], 'Sam Rivera')
        self.assertEqual(self.anon.get('/api/teams/%s/?token=nope' % code).status_code, 404)
        self.assertEqual(self.join('ZZZ-ZZZ', 'Tia Ng').status_code, 404)

    def test_coming_back_is_the_same_member_not_a_new_one(self):
        r = self.make(self.a['code'], 'Sam Rivera')
        code = r.data['team']['code']
        again = self.join(code, 'someone else', token=r.data['token'])            # same browser
        by_name = self.join(code, 'sam rivera')                                   # another browser, same name
        self.assertEqual((again.data['member']['id'], by_name.data['member']['id'], by_name.data['rejoined']), (r.data['member']['id'], r.data['member']['id'], True))
        self.assertEqual(Member.objects.count(), 1)

    def test_limits_and_closed_things(self):
        solo = self.assignment(self.ana)
        self.assertEqual(self.make(solo['code'], 'Sam').status_code, 400)        # not a team assignment
        self.assertEqual(self.make('NOSUCH22', 'Sam').status_code, 400)
        self.assertEqual(self.make(self.a['code'], '').status_code, 400)
        code = self.make(self.a['code'], 'P1').data['team']['code']
        for n in ('P2', 'P3', 'P4'):
            self.assertEqual(self.join(code, n).status_code, 200)
        self.assertEqual(self.join(code, 'P5').status_code, 400)                  # full
        with override_settings(MAX_TEAMS_PER_ASSIGNMENT=1):
            self.assertEqual(self.make(self.a['code'], 'Late').status_code, 409)
        self.ana.patch('/api/assignments/%d/' % self.a['id'], {'open': False}, format='json')
        self.assertEqual(self.make(self.a['code'], 'Late').status_code, 400)

    def test_leave(self):
        r = self.make(self.a['code'], 'Sam')
        code = r.data['team']['code']
        self.assertEqual(self.anon.post('/api/teams/%s/leave/' % code, {'token': r.data['token']}, format='json').status_code, 200)
        self.assertIsNotNone(Member.objects.get().left_at)
        self.assertEqual(self.anon.post('/api/teams/%s/leave/' % code, {'token': 'x'}, format='json').status_code, 404)

    def test_submit_keeps_one_sealed_result_per_team(self):
        r = self.make(self.a['code'], 'Sam', team='Blue')
        code, sam = r.data['team']['code'], r.data['token']
        tia = self.join(code, 'Tia').data['token']
        post = lambda token, env, **summary: self.anon.post('/api/teams/%s/submit/' % code, {'token': token, 'envelope': env, 'summary': summary}, format='json')
        self.assertEqual(post('not-a-member', self.team_env(self.a, code)).status_code, 403)
        self.assertEqual(post(sam, self.team_env(self.a, code, kid='other')).status_code, 400)
        self.assertEqual(post(sam, self.team_env(self.a, code, student='Sam Rivera')).status_code, 400)   # still no name outside the seal
        self.assertEqual(post(sam, {'wyz': 1}).status_code, 400)
        first = post(sam, self.team_env(self.a, code), earned=80, possible=100, tier='Gold')
        second = post(tia, self.team_env(self.a, code, badge='WYZ-LATE'))
        self.assertEqual((first.status_code, first.data['created'], second.status_code, second.data['created']), (201, True, 200, False))
        self.assertEqual(second.data['badge'], 'WYZ-TEAM')                        # the first file stands, for everyone
        sub = Submission.objects.get()
        self.assertEqual((sub.team.code, sub.run, json.loads(sub.envelope)['teamName']), (code, 'team:' + code, 'Blue'))
        team = Team.objects.get()
        self.assertEqual((team.status, team.progress), ('submitted', {'earned': 80, 'possible': 100, 'label': 'Gold'}))
        got = self.ana.get('/api/assignments/%d/submissions/' % self.a['id']).data
        self.assertEqual((len(got), got[0]['team']), (1, code))
        self.assertEqual(self.join(code, 'Newcomer').status_code, 400)            # a team that turned in takes no new members

    def test_teacher_board_log_close_delete_and_other_teachers(self):
        ben = self.teacher('ben@school.org')
        r = self.make(self.a['code'], 'Sam Rivera', team='Blue')
        code = r.data['team']['code']
        board = self.ana.get('/api/assignments/%d/board/' % self.a['id'])
        self.assertEqual((board.status_code, board.data['teams'][0]['name'], board.data['teams'][0]['members'][0]['name']), (200, 'Blue', 'Sam Rivera'))
        self.assertEqual(self.ana.get('/api/teams/%s/log/' % code).data['events'][0]['kind'], 'join')
        # another teacher, and nobody at all
        for client, want in ((ben, 404), (self.anon, 401)):
            self.assertEqual(client.get('/api/assignments/%d/board/' % self.a['id']).status_code, want)
            self.assertEqual(client.get('/api/teams/%s/log/' % code).status_code, want)
            self.assertEqual(client.post('/api/teams/%s/close/' % code).status_code, want)
            self.assertEqual(client.delete('/api/teams/%s/' % code).status_code, want)
        self.assertEqual(Team.objects.get().status, 'open')
        self.assertEqual(self.ana.post('/api/teams/%s/close/' % code).data['status'], 'closed')
        self.assertEqual(self.join(code, 'Tia').status_code, 400)
        self.assertEqual(self.ana.delete('/api/teams/%s/' % code).status_code, 204)
        self.assertEqual((Team.objects.count(), Member.objects.count(), Event.objects.count()), (0, 0, 0))

    def test_leaderboard_shows_team_names_and_progress_never_member_names_or_codes(self):
        one = self.make(self.a['code'], 'Sam Rivera', team='Blue')
        two = self.make(self.a['code'], 'Tia Ng', team='Red')
        text = json.dumps(two.data['leaderboard'])
        self.assertIn('Blue', text)
        for secret in ('Sam Rivera', one.data['team']['code'], one.data['token']):
            self.assertNotIn(secret, text)

    def test_team_data_goes_after_the_assignment_closes_but_the_sealed_result_stays(self):
        r = self.make(self.a['code'], 'Sam', team='Blue')
        code = r.data['team']['code']
        self.anon.post('/api/teams/%s/submit/' % code, {'token': r.data['token'], 'envelope': self.team_env(self.a, code)}, format='json')
        Assignment.objects.update(closed_at=timezone.now() - timedelta(days=3))
        call_command('purge_closed', stdout=StringIO())
        self.assertEqual(Team.objects.count(), 1)                                 # 3 days: not yet
        Assignment.objects.update(closed_at=timezone.now() - timedelta(days=8))
        call_command('purge_closed', stdout=StringIO())
        self.assertEqual((Team.objects.count(), Member.objects.count(), Event.objects.count()), (0, 0, 0))
        self.assertEqual((Submission.objects.count(), Submission.objects.get().team), (1, None))
        self.ana.delete('/api/assignments/%d/' % self.a['id'])
        self.assertEqual(Submission.objects.count(), 0)


@override_settings(SITE_ORIGINS=[SITE], CORS_ALLOWED_ORIGINS=[SITE], SIGNUP_INVITE_CODE='',
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class TeamRoom(TeamHelpers, TransactionTestCase):
    """The websocket. A TransactionTestCase, because the socket code runs in its own database thread."""

    def setUp(self):
        from channels.layers import channel_layers
        from django.core.cache import cache
        cache.clear()
        channel_layers.backends.clear()      # each test has its own event loop, so it needs its own in-memory rooms
        self.anon = APIClient()
        helper = ApiTest('run')
        helper.anon = self.anon
        self.ana = helper.teacher('ana@school.org')
        self.a = helper.assignment(self.ana, group_mode=True)
        r = self.make(self.a['code'], 'Sam Rivera', team='Blue')
        self.code, self.sam = r.data['team']['code'], r.data['token']
        self.tia = self.join(self.code, 'Tia Ng').data['token']

    def run(self, result=None):
        return TransactionTestCase.run(self, result)

    async def room(self, token, origin=SITE, code=None):
        ws = WebsocketCommunicator(application, '/ws/team/%s/?token=%s' % (code or self.code, token), headers=[(b'origin', origin.encode())])
        connected, _ = await ws.connect()
        return ws, connected

    async def until(self, ws, kind, when=lambda msg: True):
        for _ in range(12):
            msg = await ws.receive_json_from(timeout=3)
            if msg['type'] == kind and when(msg):
                return msg
        raise AssertionError('no %s message' % kind)

    async def test_who_gets_in(self):
        for token, origin, code in ((self.sam, 'https://evil.example', None), ('made-up', SITE, None), (self.sam, SITE, 'ZZZ-ZZZ')):
            ws, ok = await self.room(token, origin, code)
            self.assertFalse(ok, (token[:6], origin, code))
        ws, ok = await self.room(self.sam)
        self.assertTrue(ok)
        hello = await self.until(ws, 'hello')
        self.assertEqual((hello['you']['name'], hello['team']['name'], hello['version'], hello['assignment']['kid']), ('Sam Rivera', 'Blue', 0, self.a['kid']))
        await ws.disconnect()

    async def test_state_is_shared_and_a_stale_write_loses(self):
        sam, _ = await self.room(self.sam)
        tia, _ = await self.room(self.tia)
        await self.until(sam, 'hello'); await self.until(tia, 'hello')
        await sam.send_json_to({'type': 'state', 'version': 0, 'state': {'cables': 1}, 'summary': {'earned': 10, 'possible': 100, 'label': 'Closet'}})
        got = await self.until(tia, 'state')
        self.assertEqual((got['version'], got['state'], got['summary']['earned'], got['by']['name']), (1, {'cables': 1}, 10, 'Sam Rivera'))
        await tia.send_json_to({'type': 'state', 'version': 0, 'state': {'cables': 99}})       # based on the old version
        stale = await self.until(tia, 'state')
        self.assertEqual((stale.get('stale'), stale['version'], stale['state']), (True, 1, {'cables': 1}))
        team = await sync_to_async(Team.objects.get)()
        self.assertEqual((team.state, team.state_version, team.status, team.percent), ({'cables': 1}, 1, 'working', 10.0))
        await sam.disconnect(); await tia.disconnect()

    async def test_events_positions_presence_and_heartbeat(self):
        sam, _ = await self.room(self.sam)
        await self.until(sam, 'hello')
        tia, _ = await self.room(self.tia)
        await self.until(tia, 'hello')
        presence = await self.until(sam, 'presence', lambda m: all(x['online'] for x in m['members']))   # his own arrival comes first
        self.assertEqual(sorted((m['name'], m['online']) for m in presence['members']), [('Sam Rivera', True), ('Tia Ng', True)])
        await sam.send_json_to({'type': 'event', 't': 12.5, 'kind': 'cable', 'data': {'from': 'modem', 'to': 'router'}})
        ev = await self.until(tia, 'event')
        self.assertEqual((ev['member']['name'], ev['kind'], ev['t'], ev['data']['to']), ('Sam Rivera', 'cable', 12.5, 'router'))
        await sam.send_json_to({'type': 'pos', 'map': 'street', 'x': 4, 'y': 7, 'facing': 'up', 'secret': 'dropped'})
        pos = await self.until(tia, 'pos')
        self.assertEqual((pos['member']['name'], pos['x'], pos['y'], 'secret' in pos), ('Sam Rivera', 4, 7, False))
        await sam.send_json_to({'type': 'heartbeat', 'activeSeconds': 42})
        await sam.send_json_to({'type': 'status', 'phase': 'work'})
        await sam.send_json_to({'type': 'ping'})
        await self.until(sam, 'pong')
        member = await sync_to_async(Member.objects.get)(name='Sam Rivera')
        self.assertEqual((member.active_seconds, member.event_count), (42, 2))          # join + cable; positions are never stored
        self.assertEqual(await sync_to_async(Event.objects.filter(kind='pos').count)(), 0)
        await sam.disconnect()
        gone = await self.until(tia, 'presence', lambda m: any(not x['online'] for x in m['members']))
        self.assertEqual([m['online'] for m in gone['members'] if m['name'] == 'Sam Rivera'], [False])
        await tia.disconnect()

    async def test_turning_in_reaches_the_whole_room_and_then_the_state_is_frozen(self):
        sam, _ = await self.room(self.sam)
        tia, _ = await self.room(self.tia)
        await self.until(sam, 'hello'); await self.until(tia, 'hello')
        r = await sync_to_async(self.anon.post)('/api/teams/%s/submit/' % self.code, {'token': self.sam, 'envelope': self.team_env(self.a, self.code)}, format='json')
        self.assertEqual(r.status_code, 201)
        done = await self.until(tia, 'submitted')
        self.assertEqual((done['badge'], done['by']['name'], done['envelope']['team']), ('WYZ-TEAM', 'Sam Rivera', self.code))
        await tia.send_json_to({'type': 'state', 'version': 0, 'state': {'late': True}})
        self.assertIn('finished', (await self.until(tia, 'error'))['detail'])
        await sam.disconnect(); await tia.disconnect()

    async def test_the_teacher_closing_tells_the_room(self):
        sam, _ = await self.room(self.sam)
        await self.until(sam, 'hello')
        r = await sync_to_async(self.ana.post)('/api/teams/%s/close/' % self.code)
        self.assertEqual(r.status_code, 200)
        self.assertIn('closed', (await self.until(sam, 'closed'))['reason'])
        await sam.disconnect()
        ws, ok = await self.room(self.tia)
        self.assertFalse(ok)                                                             # a closed team takes no connections
