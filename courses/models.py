from django.conf import settings
from django.db import models


class Course(models.Model):
    """A teacher's own course: a syllabus and an ordered list of journeys of chapters.

    Chapters are named by their slug in the site's catalog (src/data/chapters/ in wyzcon-worlds).
    The server does not know the catalog, so it checks only that each slug is shaped right; the
    site shows a chapter it no longer has as "no longer in the catalog".

    `journeys` is a list of {id, title, goal, story, chapters: [{chapter, beat}]}.
    Nothing here is about students: a course holds no names, results or class lists.
    """

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='courses')
    title = models.CharField(max_length=120)
    subject = models.CharField(max_length=40, blank=True)
    level = models.CharField(max_length=120, blank=True)
    summary = models.CharField(max_length=300, blank=True)
    based_on = models.CharField(max_length=80, blank=True)     # a catalog course's slug, if it began as a copy
    overview = models.TextField(blank=True)
    outcomes = models.TextField(blank=True)                    # one per line
    prerequisites = models.CharField(max_length=300, blank=True)
    story = models.TextField(blank=True)
    policies = models.TextField(blank=True)
    pacing = models.TextField(blank=True)
    journeys = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
