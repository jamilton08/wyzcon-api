"""How a team, a member and a board look as JSON, and how updates reach the rooms.

The shapes match what the lesson kit's team code already reads (it was written against the
TechHub backend), so the kit needs no change to understand them.
"""
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.db.models import Count
from django.utils import timezone

from .models import Event, Member, Team


def team_group(code):
    return 'team_' + code.replace('-', '')


def member_json(m, full=False):
    d = {'id': str(m.id), 'name': m.name, 'role': m.role, 'online': m.online, 'joinedAt': m.joined_at.isoformat(),
         'events': m.event_count, 'activeSeconds': m.active_seconds}
    if m.left_at:
        d['leftAt'] = m.left_at.isoformat()
    if full:
        d['lastSeen'] = m.last_seen.isoformat()
        d['rejoins'] = m.rejoins
    return d


def assignment_json(a):
    """The assignment as a team member's page sees it. The teacher's key rides along: results are sealed to it."""
    return {
        'id': a.code, 'code': a.code, 'title': a.title, 'klass': a.class_label, 'lesson': a.world.split('/')[-1], 'world': a.world,
        'groupMode': a.group_mode, 'maxMembers': a.max_members if a.group_mode else 1,
        'dueAt': a.due_at.isoformat() if a.due_at else None, 'isOpen': a.is_open, 'status': 'open' if a.is_open else 'closed',
        'showLeaderboard': a.show_leaderboard, 'teacherKey': a.public_jwk, 'kid': a.kid,
    }


def team_json(team, full=False, with_state=False):
    members = list(team.members.all())
    d = {
        'code': team.code, 'name': team.display_name, 'status': team.status, 'phase': team.phase,
        'startedAt': team.started_at.isoformat(), 'elapsedSeconds': team.elapsed_seconds,
        'submittedAt': team.submitted_at.isoformat() if team.submitted_at else None,
        'version': team.state_version, 'progress': team.progress, 'percent': team.percent,
        'members': [member_json(m, full=full) for m in members], 'online': sum(1 for m in members if m.online),
    }
    if with_state:
        d['state'] = team.state
    if full:
        d['lastActivity'] = team.last_activity.isoformat()
    return d


def leaderboard_json(assignment):
    """What other teams see: team names and progress. Never codes, never member names."""
    rows = []
    for t in assignment.teams.prefetch_related('members').exclude(status=Team.CLOSED):
        members = list(t.members.all())
        rows.append({
            'name': t.display_name, 'status': t.status, 'phase': t.phase,
            'members': sum(1 for m in members if m.left_at is None), 'online': sum(1 for m in members if m.online),
            'percent': t.percent, 'label': (t.progress or {}).get('label'),
            'elapsedSeconds': t.elapsed_seconds, 'submittedAt': t.submitted_at.isoformat() if t.submitted_at else None,
        })
    rows.sort(key=lambda r: (-(r['percent'] or 0), r['status'] != 'submitted', r['elapsedSeconds']))
    return rows


def board_json(assignment):
    """What the assignment's own teacher sees: every team, with its members."""
    teams = []
    for t in assignment.teams.prefetch_related('members').annotate(n_events=Count('events')):
        d = team_json(t, full=True)
        d['events'] = t.n_events
        teams.append(d)
    return {'teams': teams, 'at': timezone.now().isoformat()}


def _send(group, payload):
    layer = get_channel_layer()
    if layer is not None:
        async_to_sync(layer.group_send)(group, {'type': 'room.message', 'payload': payload})


def push_to_team(team, payload):
    _send(team_group(team.code), payload)


def push_presence(team):
    push_to_team(team, {'type': 'presence', 'members': [member_json(m) for m in team.members.all()], 'status': team.status})


def push_leaderboard(assignment):
    if not assignment.show_leaderboard:
        return
    rows = leaderboard_json(assignment)
    for code in assignment.teams.exclude(status=Team.CLOSED).values_list('code', flat=True):
        _send(team_group(code), {'type': 'leaderboard', 'teams': rows})


def record_event(team, member, t, kind, data=None):
    """Store one log entry (up to the cap per team) and count it on the member."""
    if team.events.count() < settings.TEAM_EVENT_CAP:
        Event.objects.create(team=team, member=member, t=float(t or 0), kind=str(kind)[:40], data=data)
    if member is not None:
        Member.objects.filter(pk=member.pk).update(event_count=member.event_count + 1, last_seen=timezone.now())
        member.event_count += 1
    Team.objects.filter(pk=team.pk).update(last_activity=timezone.now())


def touch_status(team, phase=None):
    """Record the phase the kit reports, and move a fresh team to 'working' once someone starts."""
    changed = False
    if phase in ('intro', 'work', 'end') and phase != team.phase:
        team.phase = phase
        changed = True
    if team.status == Team.OPEN and phase in ('work', 'end'):
        team.status = Team.WORKING
        changed = True
    if changed:
        team.save(update_fields=['phase', 'status'])
    return changed
