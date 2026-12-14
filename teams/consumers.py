"""The team room:  wss://<api>/ws/team/<CODE>/?token=<member token>

  server -> client
    hello        { team, assignment, members, you, state, version, leaderboard }
    presence     { members, status }                      someone joined, left, connected or dropped
    event        { member, t, kind, data, at }            a teammate did something
    state        { version, state, summary, by, stale? }  the shared state changed
    leaderboard  { teams }                                other teams' progress
    submitted    { badge, by, at, envelope, summary }     the team turned in
    closed       { reason }
    error        { detail }
  client -> server
    event        { t, kind, data }
    state        { version, state, summary }               version = the one this change was based on
    status       { phase }                                 intro | work | end
    heartbeat    { activeSeconds }                         about every 15 s
    pos          { map, x, y, facing, look, ... }          where this member's character is: relayed, never stored
    ping         {}                                        -> pong
"""
import json
import time
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Member, Team
from .services import (assignment_json, leaderboard_json, member_json, push_leaderboard, push_presence, push_to_team,
                       record_event, team_group, team_json, touch_status)

POS_KEYS = ('map', 'x', 'y', 'facing', 'moving', 'look', 'driving', 'car', 'vehicle', 'in')
POS_MIN_INTERVAL = 0.04      # 25 a second per socket is plenty; faster ones are dropped


class TeamConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.code = self.scope['url_route']['kwargs']['code'].upper()
        token = (parse_qs(self.scope.get('query_string', b'').decode()).get('token') or [''])[0]
        self.member_id = None
        if not await self._attach(token):
            await self.close(code=4401)
            return
        self.group = team_group(self.code)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        await self.send_json(await self._hello())
        await self._presence_changed()

    async def disconnect(self, close_code):
        if self.member_id is not None:
            await self._detach()
            await self.channel_layer.group_discard(self.group, self.channel_name)
            await self._presence_changed()

    async def receive_json(self, msg, **kwargs):
        if not isinstance(msg, dict):
            return
        kind = msg.get('type')
        if kind == 'ping':
            await self.send_json({'type': 'pong'})
        elif kind == 'heartbeat':
            await self._heartbeat(msg.get('activeSeconds'))
        elif kind == 'event':
            await self._event(msg)
        elif kind == 'state':
            reply = await self._state(msg)
            if reply:
                await self.send_json(reply)
        elif kind == 'status':
            await self._status(msg.get('phase'))
        elif kind == 'pos':
            await self._pos(msg)
        else:
            await self.send_json({'type': 'error', 'detail': 'Unknown message type.'})

    async def room_message(self, event):
        await self.send_json(event['payload'])

    async def _pos(self, msg):
        now = time.monotonic()
        if now - getattr(self, '_last_pos', 0) < POS_MIN_INTERVAL:
            return
        self._last_pos = now
        payload = {'type': 'pos', 'member': {'id': str(self.member_id), 'name': self.member_name}}
        for k in POS_KEYS:
            if k in msg:
                v = msg[k]
                if isinstance(v, (str, int, float, bool)) or v is None or (k == 'look' and isinstance(v, dict) and len(v) <= 8):
                    payload[k] = v[:60] if isinstance(v, str) else v
        await self.channel_layer.group_send(self.group, {'type': 'room.message', 'payload': payload})

    @database_sync_to_async
    def _attach(self, token):
        m = Member.by_token(token, self.code)
        if not m or m.team.status == Team.CLOSED:
            return False
        self.member_id, self.member_name, self.team_id = m.pk, m.name, m.team_id
        Member.objects.filter(pk=m.pk).update(connections=m.connections + 1, last_seen=timezone.now(), left_at=None)
        return True

    @database_sync_to_async
    def _detach(self):
        m = Member.objects.filter(pk=self.member_id).first()
        if m:
            Member.objects.filter(pk=m.pk).update(connections=max(0, m.connections - 1), last_seen=timezone.now())

    @database_sync_to_async
    def _hello(self):
        team = Team.objects.select_related('assignment').prefetch_related('members').get(pk=self.team_id)
        a = team.assignment
        return {
            'type': 'hello', 'team': team_json(team, with_state=True), 'assignment': assignment_json(a),
            'members': [member_json(m) for m in team.members.all()], 'you': member_json(team.members.get(pk=self.member_id)),
            'state': team.state, 'version': team.state_version,
            'leaderboard': leaderboard_json(a) if a.show_leaderboard else None, 'serverTime': timezone.now().isoformat(),
        }

    @database_sync_to_async
    def _presence_changed(self):
        team = Team.objects.select_related('assignment').prefetch_related('members').filter(pk=self.team_id).first()
        if team:
            push_presence(team)
            push_leaderboard(team.assignment)

    @database_sync_to_async
    def _heartbeat(self, active):
        try:
            active = max(0, int(active or 0))
        except (TypeError, ValueError):
            active = 0
        Member.objects.filter(pk=self.member_id).update(active_seconds=active, last_seen=timezone.now())

    @database_sync_to_async
    def _event(self, msg):
        team, me = Team.objects.get(pk=self.team_id), Member.objects.get(pk=self.member_id)
        data = msg.get('data')
        if data is not None and len(json.dumps(data)) > 20000:
            data = {'_truncated': True}
        try:
            t = float(msg.get('t') or 0)
        except (TypeError, ValueError):
            t = 0.0
        kind = str(msg.get('kind') or 'event')[:40]
        record_event(team, me, t, kind, data)
        push_to_team(team, {'type': 'event', 'member': {'id': str(me.id), 'name': me.name}, 't': t, 'kind': kind, 'data': data, 'at': timezone.now().isoformat()})

    @database_sync_to_async
    def _state(self, msg):
        """Store the shared state: last write wins, by version. Answers this socket only when its write was stale."""
        state = msg.get('state')
        if state is not None and len(json.dumps(state)) > settings.TEAM_STATE_MAX_BYTES:
            return {'type': 'error', 'detail': 'State is too large to share.'}
        progress_changed = False
        with transaction.atomic():
            team = Team.objects.select_for_update().select_related('assignment').get(pk=self.team_id)
            me = Member.objects.get(pk=self.member_id)
            if team.status in (Team.CLOSED, Team.SUBMITTED):
                return {'type': 'error', 'detail': 'This team is finished; changes are no longer shared.'}
            try:
                base = int(msg['version']) if msg.get('version') is not None else team.state_version
            except (TypeError, ValueError):
                base = team.state_version
            if base != team.state_version:
                return {'type': 'state', 'version': team.state_version, 'state': team.state, 'summary': team.progress, 'by': None, 'stale': True}
            team.state = state
            team.state_version += 1
            summary = msg.get('summary')
            if isinstance(summary, dict):
                progress = {'earned': summary.get('earned'), 'possible': summary.get('possible'), 'label': summary.get('label')}
                progress_changed = progress != team.progress
                team.progress = progress
            team.last_activity = timezone.now()
            if team.status == Team.OPEN:
                team.status = Team.WORKING
            team.save()
        push_to_team(team, {'type': 'state', 'version': team.state_version, 'state': team.state, 'summary': team.progress, 'by': {'id': str(me.id), 'name': me.name}})
        if progress_changed:
            push_leaderboard(team.assignment)
        return None

    @database_sync_to_async
    def _status(self, phase):
        team = Team.objects.select_related('assignment').get(pk=self.team_id)
        if touch_status(team, phase):
            push_presence(team)
            push_leaderboard(team.assignment)
