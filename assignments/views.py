import hashlib
import json
import re

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import runs
from .envelope import BadEnvelope, parse
from .models import Assignment, Submission, new_code

WORLD = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9]+(?:-[a-z0-9]+)*$')


def bad(message, status=400):
    return Response({'detail': message}, status=status)


def receipt(envelope_text):
    """A short code anyone holding the file can recompute: the start of its SHA-256."""
    return hashlib.sha256(envelope_text.encode()).hexdigest()[:12].upper()


# ---------------------------------------------------------------- students: no sign-in


class OpenAssignment(APIView):
    """GET /api/a/<code>/  What a student's page needs to start: the world, the key to seal to, a run id."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = 'open'

    def get(self, request, code):
        a = get_object_or_404(Assignment, code=code.upper())
        out = {'code': a.code, 'world': a.world, 'title': a.title, 'class_label': a.class_label, 'due_at': a.due_at, 'open': a.is_open,
               'group_mode': a.group_mode, 'max_members': a.max_members if a.group_mode else 1}
        if a.is_open:
            out.update({'kid': a.kid, 'public_jwk': a.public_jwk, 'run': runs.issue(a)})
        return Response(out)


class Submit(APIView):
    """POST /api/a/<code>/submissions/  Body: the sealed result file. Nothing else is accepted or kept."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = 'submit'

    def post(self, request, code):
        a = get_object_or_404(Assignment, code=code.upper())
        if not a.is_open:
            return bad('This assignment is closed. Your teacher can reopen it, or take the file you download.', 409)
        raw = request.body
        if len(raw) > settings.MAX_ENVELOPE_BYTES:
            return bad('This result is too large to send.', 413)
        try:
            text = raw.decode('utf-8')
            env = parse(text)
        except (BadEnvelope, UnicodeDecodeError) as e:
            return bad(str(e) if isinstance(e, BadEnvelope) else 'This is not a Wyzcon result file.')
        if env['kid'] != a.kid:
            return bad('This result was sealed for a different assignment.')
        try:
            run, opened_at = runs.check(env['run'], a)
        except runs.BadRun as e:
            return bad(str(e))

        def answer(sub, status):
            return Response({'ok': True, 'receipt': receipt(sub.envelope), 'received_at': sub.received_at}, status=status)

        again = a.submissions.filter(run=run).first()
        if again:                                     # the same run sent twice: the first one stands
            return answer(again, 200)
        if a.submissions.count() >= settings.MAX_RESULTS_PER_ASSIGNMENT:
            return bad('This assignment has reached its limit of results. Tell your teacher.', 409)
        try:
            with transaction.atomic():
                sub = Submission.objects.create(assignment=a, envelope=text, kid=env['kid'], run=run, opened_at=opened_at)
        except IntegrityError:
            return answer(a.submissions.get(run=run), 200)
        return answer(sub, 201)


# ---------------------------------------------------------------- the signed-in teacher: own rows only


def assignment_json(a, results=None):
    return {
        'id': a.pk, 'code': a.code, 'world': a.world, 'title': a.title, 'class_label': a.class_label,
        'due_at': a.due_at, 'kid': a.kid, 'open': a.is_open, 'created_at': a.created_at, 'closed_at': a.closed_at,
        'results': a.submissions.count() if results is None else results,
        'group_mode': a.group_mode, 'max_members': a.max_members, 'show_leaderboard': a.show_leaderboard,
    }


def read_fields(data, a):
    """Apply title, class_label and due_at from a request to an assignment. Returns an error message or None."""
    if 'title' in data:
        if not isinstance(data['title'], str):
            return 'The title must be text.'
        a.title = data['title'].strip()[:160]
    if 'class_label' in data:
        if not isinstance(data['class_label'], str):
            return 'The class label must be text.'
        a.class_label = data['class_label'].strip()[:80]
    for flag in ('group_mode', 'show_leaderboard'):
        if flag in data:
            if not isinstance(data[flag], bool):
                return '"%s" must be true or false.' % flag
            setattr(a, flag, data[flag])
    if 'max_members' in data:
        n = data['max_members']
        if not isinstance(n, int) or isinstance(n, bool) or not 2 <= n <= 8:
            return 'A team can have 2 to 8 students.'
        a.max_members = n
    if 'due_at' in data:
        due = data['due_at']
        if due in (None, ''):
            a.due_at = None
        else:
            when = parse_datetime(due) if isinstance(due, str) else None
            if when is None or timezone.is_naive(when):
                return 'Send the due date as a full time with its zone, like 2027-01-15T15:00:00-05:00.'
            a.due_at = when
    return None


class Assignments(APIView):
    def get(self, request):
        rows = request.user.assignments.annotate(n=Count('submissions'))
        return Response([assignment_json(a, a.n) for a in rows])

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        key = getattr(request.user, 'key', None)
        if not key:
            return bad('Set up your grading key before making an assignment.', 409)
        world = data.get('world')
        if not isinstance(world, str) or not WORLD.match(world) or len(world) > 120:
            return bad('Pick a world from the catalog, as "<track>/<world>".')
        a = Assignment(teacher=request.user, world=world, kid=key.kid, public_jwk=key.public_jwk)
        error = read_fields(data, a)
        if error:
            return bad(error)
        for _ in range(8):
            a.code = new_code()
            try:
                with transaction.atomic():
                    a.save()
                break
            except IntegrityError:
                continue
        else:
            return bad('Could not make a code. Try again.', 503)
        return Response(assignment_json(a, 0), status=201)


class OneAssignment(APIView):
    def find(self, request, pk):
        # Another teacher's assignment is "not found", never "forbidden".
        return get_object_or_404(Assignment, pk=pk, teacher=request.user)

    def get(self, request, pk):
        return Response(assignment_json(self.find(request, pk)))

    def patch(self, request, pk):
        a = self.find(request, pk)
        data = request.data if isinstance(request.data, dict) else {}
        error = read_fields(data, a)
        if error:
            return bad(error)
        if 'open' in data:
            if not isinstance(data['open'], bool):
                return bad('"open" must be true or false.')
            a.closed_at = None if data['open'] else (a.closed_at or timezone.now())
        a.save()
        if not a.is_open:
            from teams.services import push_to_team
            for team in a.teams.exclude(status='closed'):
                push_to_team(team, {'type': 'closed', 'reason': 'Your teacher closed this assignment.'})
        return Response(assignment_json(a))

    def delete(self, request, pk):
        self.find(request, pk).delete()               # its results go with it
        return Response(status=204)


class Submissions(APIView):
    """GET /api/assignments/<id>/submissions/  The sealed files, to be opened in the teacher's browser."""

    def get(self, request, pk):
        a = get_object_or_404(Assignment, pk=pk, teacher=request.user)
        return Response([
            {'id': s.pk, 'run': s.run, 'kid': s.kid, 'opened_at': s.opened_at, 'received_at': s.received_at,
             'receipt': receipt(s.envelope), 'envelope': json.loads(s.envelope), 'team': s.team.code if s.team else None}
            for s in a.submissions.select_related('team')
        ])
