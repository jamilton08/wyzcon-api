import re

from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Course

SLUG = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')

# Longest each text may be, in characters.
TEXT = {
    'title': 120, 'subject': 40, 'level': 120, 'summary': 300, 'based_on': 80,
    'overview': 6000, 'outcomes': 3000, 'prerequisites': 300, 'story': 2000, 'policies': 4000, 'pacing': 3000,
}
JOURNEY_TEXT = {'title': 120, 'goal': 300, 'story': 1500}
BEAT = 300


def bad(message, status=400):
    return Response({'detail': message}, status=status)


def course_json(c):
    out = {'id': c.pk, 'created_at': c.created_at, 'updated_at': c.updated_at, 'journeys': c.journeys}
    out.update({k: getattr(c, k) for k in TEXT})
    return out


def read_journeys(raw):
    """The journeys as sent, checked and tidied. Returns (journeys, error)."""
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return None, '"journeys" must be a list.'
    if len(raw) > settings.MAX_JOURNEYS_PER_COURSE:
        return None, 'A course can have at most %d journeys.' % settings.MAX_JOURNEYS_PER_COURSE
    out, ids = [], set()
    for n, j in enumerate(raw, start=1):
        if not isinstance(j, dict):
            return None, 'Journey %d is not shaped right.' % n
        journey = {}
        for field, most in JOURNEY_TEXT.items():
            value = j.get(field, '')
            if not isinstance(value, str):
                return None, 'Journey %d: "%s" must be text.' % (n, field)
            if len(value.strip()) > most:
                return None, 'Journey %d: "%s" can be at most %d characters.' % (n, field, most)
            journey[field] = value.strip()
        jid = j.get('id')
        if not (isinstance(jid, str) and SLUG.match(jid) and len(jid) <= 60) or jid in ids:
            jid = 'journey-%d' % n
            while jid in ids:
                jid += '-x'
        ids.add(jid)
        journey['id'] = jid
        chapters = j.get('chapters', [])
        if not isinstance(chapters, list):
            return None, 'Journey %d: "chapters" must be a list.' % n
        if len(chapters) > settings.MAX_CHAPTERS_PER_JOURNEY:
            return None, 'Journey %d: a journey can have at most %d chapters.' % (n, settings.MAX_CHAPTERS_PER_JOURNEY)
        items = []
        for item in chapters:
            if isinstance(item, str):
                item = {'chapter': item}
            if not isinstance(item, dict):
                return None, 'Journey %d: a chapter is not shaped right.' % n
            slug, beat = item.get('chapter'), item.get('beat', '')
            if not (isinstance(slug, str) and SLUG.match(slug) and len(slug) <= 80):
                return None, 'Journey %d: "%s" is not a chapter name.' % (n, str(slug)[:40])
            if not isinstance(beat, str) or len(beat.strip()) > BEAT:
                return None, 'Journey %d: a story note can be at most %d characters.' % (n, BEAT)
            items.append({'chapter': slug, 'beat': beat.strip()})
        journey['chapters'] = items
        out.append(journey)
    return out, None


def read_course(data, course):
    """Put the sent fields on the course. Returns an error message, or None."""
    for field, most in TEXT.items():
        value = data.get(field, '')
        if value is None:
            value = ''
        if not isinstance(value, str):
            return '"%s" must be text.' % field
        value = value.strip()
        if len(value) > most:
            return '"%s" can be at most %d characters.' % (field, most)
        setattr(course, field, value)
    if not course.title:
        return 'Give the course a title.'
    if course.subject and not SLUG.match(course.subject):
        return '"subject" is not a subject name.'
    if course.based_on and not SLUG.match(course.based_on):
        return '"based_on" is not a course name.'
    journeys, error = read_journeys(data.get('journeys'))
    if error:
        return error
    course.journeys = journeys
    return None


class Courses(APIView):
    """GET /api/courses/  the teacher's own courses.  POST  a new one."""

    throttle_scope = 'courses'

    def get(self, request):
        return Response([course_json(c) for c in request.user.courses.all()])

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        if request.user.courses.count() >= settings.MAX_COURSES_PER_TEACHER:
            return bad('You have %d courses, the most one account can keep. Delete one to make another.' % settings.MAX_COURSES_PER_TEACHER, 409)
        c = Course(teacher=request.user)
        error = read_course(data, c)
        if error:
            return bad(error)
        c.save()
        return Response(course_json(c), status=201)


class OneCourse(APIView):
    """GET, PUT (the whole course, as the editor has it) or DELETE /api/courses/<id>/."""

    throttle_scope = 'courses'

    def find(self, request, pk):
        # Another teacher's course is "not found", never "forbidden".
        return get_object_or_404(Course, pk=pk, teacher=request.user)

    def get(self, request, pk):
        return Response(course_json(self.find(request, pk)))

    def put(self, request, pk):
        c = self.find(request, pk)
        data = request.data if isinstance(request.data, dict) else {}
        error = read_course(data, c)
        if error:
            return bad(error)
        c.save()
        return Response(course_json(c))

    def delete(self, request, pk):
        self.find(request, pk).delete()
        return Response(status=204)
