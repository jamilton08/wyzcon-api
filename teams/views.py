"""The REST side of teams.

Students (no account; a member token is their identity in one team):
    POST /api/teams/                  make a team     {assignment: <code>, name, team?, role?}
    POST /api/teams/join/             join one        {code, name, role?, token?}
    GET  /api/teams/<code>/?token=    the team with its shared state (after a reload)
    POST /api/teams/<code>/submit/    {token, envelope, summary}
    POST /api/teams/<code>/leave/     {token}

The assignment's own teacher:
    GET    /api/assignments/<id>/board/   every team and its members, for the live board
    GET    /api/teams/<code>/log/         one team's members and log
    POST   /api/teams/<code>/close/       no more joins or changes
    DELETE /api/teams/<code>/
"""
import json

from django.conf import settings
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from assignments.envelope import BadEnvelope, parse
from assignments.models import Assignment, Submission
from assignments.views import receipt

from .models import Member, Team
from .services import (assignment_json, board_json, leaderboard_json, member_json, push_leaderboard, push_presence,
                       push_to_team, record_event, team_json)


def bad(message, status=400):
    return Response({'detail': message}, status=status)


def clean(data, name, limit):
    value = data.get(name) if isinstance(data, dict) else None
    return value.strip()[:limit] if isinstance(value, str) else ''


def joined(member, team):
    """What the kit gets back from make, join and reload."""
    a = team.assignment
    return {'token': member.token, 'member': member_json(member), 'team': team_json(team, with_state=True),
            'assignment': assignment_json(a), 'leaderboard': leaderboard_json(a) if a.show_leaderboard else None}


class Public(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]


class MakeTeam(Public):
    throttle_scope = 'join'

    @transaction.atomic
    def post(self, request):
        data = request.data
        a = Assignment.objects.filter(code=clean(data, 'assignment', 12).upper()).first()
        name = clean(data, 'name', 60)
        if not a or not name:
            return bad('Open the assignment link your teacher gave you, and type your name.')
        if not a.is_open:
            return bad('That assignment is not open.')
        if not a.group_mode:
            return bad('That assignment is for one student at a time, not teams.')
        if a.teams.count() >= settings.MAX_TEAMS_PER_ASSIGNMENT:
            return bad('This assignment has as many teams as it can hold. Join one, or tell your teacher.', 409)
        team = Team.objects.create(assignment=a, name=clean(data, 'team', 60))
        member = Member.join(team, name, clean(data, 'role', 30))
        record_event(team, member, 0, 'join', {'created': True})
        push_leaderboard(a)
        return Response(joined(member, team), status=201)


class JoinTeam(Public):
    throttle_scope = 'join'

    @transaction.atomic
    def post(self, request):
        data = request.data
        name = clean(data, 'name', 60)
        team = Team.objects.select_for_update().select_related('assignment').filter(code=clean(data, 'code', 7).upper()).first()
        if not team:
            return bad('No team has that code. Check it with your teammates.', 404)
        if not name:
            return bad('Type your name to join.')
        a = team.assignment
        if team.status == Team.CLOSED:
            return bad('That team was closed by the teacher.')
        # Coming back: the same token, or the same name, is the same member. A reload must not make a second one.
        member = Member.by_token(data.get('token') if isinstance(data, dict) else None, team.code)
        rejoined = False
        if member is None:
            member = team.members.filter(name__iexact=name).first()
            rejoined = member is not None
        if member is None:
            if not a.is_open:
                return bad('That assignment is not open any more.')
            if team.status == Team.SUBMITTED:
                return bad('That team already turned its work in. Ask your teacher.')
            if team.members.filter(left_at__isnull=True).count() >= (a.max_members if a.group_mode else 1):
                return bad('That team is full (%d students).' % a.max_members)
            member = Member.join(team, name, clean(data, 'role', 30))
            record_event(team, member, 0, 'join')
        else:
            if rejoined:
                member.rejoins += 1
            member.left_at = None
            member.role = clean(data, 'role', 30) or member.role
            member.last_seen = timezone.now()
            member.save()
            if rejoined:
                record_event(team, member, 0, 'rejoin')
        push_presence(team)
        push_leaderboard(a)
        out = joined(member, team)
        out['rejoined'] = rejoined
        return Response(out)


class OneTeam(APIView):
    """GET is a member's (token in the address). DELETE is the teacher's (signed in)."""

    permission_classes = [AllowAny]

    def get(self, request, code):
        member = Member.by_token(request.query_params.get('token', ''), code.upper())
        if not member:
            return bad('Not a member of that team.', 404)
        return Response(joined(member, member.team))

    def delete(self, request, code):
        if not request.user:
            return bad('Sign in again.', 401)
        team = own_team(request, code)
        push_to_team(team, {'type': 'closed', 'reason': 'Your teacher removed this team.'})
        team.delete()
        return Response(status=204)


class Leave(Public):
    def post(self, request, code):
        member = Member.by_token(request.data.get('token') if isinstance(request.data, dict) else None, code.upper())
        if not member:
            return bad('Not a member of that team.', 404)
        member.left_at = timezone.now()
        member.save(update_fields=['left_at'])
        record_event(member.team, member, 0, 'leave')
        push_presence(member.team)
        return Response({'ok': True})


class SubmitTeam(Public):
    throttle_scope = 'submit'

    def post(self, request, code):
        data = request.data if isinstance(request.data, dict) else {}
        member = Member.by_token(data.get('token'), code.upper())
        if not member:
            return bad('Not a member of that team.', 403)
        with transaction.atomic():
            team = Team.objects.select_for_update().select_related('assignment').get(pk=member.team_id)
            a = team.assignment
            if team.status == Team.CLOSED:
                return bad('That team is closed.')
            text = json.dumps(data.get('envelope'))
            if len(text.encode()) > settings.MAX_ENVELOPE_BYTES:
                return bad('This result is too large to send.', 413)
            try:
                env = parse(text, team=True)
            except BadEnvelope as e:
                return bad(str(e))
            if env['kid'] != a.kid:
                return bad('This result was sealed for a different assignment.')
            run = 'team:' + team.code
            sub = a.submissions.filter(run=run).first()   # a second teammate turning in gets the first file back
            created = False
            if sub is None:
                try:
                    with transaction.atomic():
                        sub = Submission.objects.create(assignment=a, team=team, envelope=text, kid=env['kid'], run=run, opened_at=team.started_at)
                    created = True
                except IntegrityError:
                    sub = a.submissions.get(run=run)
            now = timezone.now()
            if team.status != Team.SUBMITTED:
                team.status, team.submitted_at, team.phase = Team.SUBMITTED, now, 'end'
            summary = data.get('summary') if isinstance(data.get('summary'), dict) else {}
            if summary.get('possible'):
                team.progress = {'earned': summary.get('earned'), 'possible': summary.get('possible'), 'label': summary.get('tier') or 'Submitted'}
            team.last_activity = now
            team.save()
            if created:
                record_event(team, member, 0, 'submit')
        stored = json.loads(sub.envelope)
        payload = {'type': 'submitted', 'badge': stored.get('badge'), 'by': {'id': str(member.id), 'name': member.name},
                   'at': sub.received_at.isoformat(), 'envelope': stored, 'summary': team.progress}
        push_to_team(team, payload)
        push_presence(team)
        push_leaderboard(a)
        return Response({'ok': True, 'created': created, 'receipt': receipt(sub.envelope), 'badge': stored.get('badge'),
                         'envelope': stored, 'submittedAt': team.submitted_at.isoformat()}, status=201 if created else 200)


# ---------------------------------------------------------------- the assignment's own teacher


def own_team(request, code):
    # Another teacher's team is "not found", like another teacher's assignment.
    return get_object_or_404(Team.objects.select_related('assignment'), code=code.upper(), assignment__teacher=request.user)


class Board(APIView):
    def get(self, request, pk):
        return Response(board_json(get_object_or_404(Assignment, pk=pk, teacher=request.user)))


class TeamLog(APIView):
    def get(self, request, code):
        team = own_team(request, code)
        events = [{'t': e.t, 'kind': e.kind, 'data': e.data, 'at': e.created_at.isoformat(), 'member': e.member.name if e.member else None}
                  for e in team.events.select_related('member')]
        return Response({'team': team_json(team, full=True), 'events': events})


class CloseTeam(APIView):
    def post(self, request, code):
        team = own_team(request, code)
        if team.status != Team.SUBMITTED:
            team.status = Team.CLOSED
            team.save(update_fields=['status'])
        push_to_team(team, {'type': 'closed', 'reason': 'Your teacher closed this team.'})
        return Response(team_json(team, full=True))
