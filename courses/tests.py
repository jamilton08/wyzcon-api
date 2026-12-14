from django.test import override_settings

from config.testing import SITE, ApiTest


def course(**changes):
    body = {
        'title': 'Networking, my way',
        'subject': 'it-networking',
        'level': 'Grades 10 to 12',
        'summary': 'The home networks journey, then forensics.',
        'based_on': 'networking-fundamentals',
        'overview': 'First paragraph.\n\nSecond paragraph.',
        'outcomes': 'Cable a network.\nRead ipconfig.',
        'policies': 'Late work loses 10%.',
        'journeys': [
            {'id': 'home-networks', 'title': 'Home networks', 'story': 'Two families.', 'chapters': [
                {'chapter': 'home-network-setup', 'beat': 'The modem is on the floor.'},
                'manolo-house-network',
            ]},
            {'title': 'Forensics', 'chapters': [{'chapter': 'seized-drive-forensics'}]},
        ],
    }
    body.update(changes)
    return body


class CourseTests(ApiTest):
    def test_make_read_change_delete(self):
        t = self.teacher('a@school.example', with_key=False)    # a course needs no grading key
        r = t.post('/api/courses/', course(), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        c = r.data
        self.assertEqual(c['title'], 'Networking, my way')
        self.assertEqual(c['journeys'][0]['chapters'][1], {'chapter': 'manolo-house-network', 'beat': ''})
        self.assertEqual(c['journeys'][1]['id'], 'journey-2')           # made up when none is sent

        self.assertEqual([x['id'] for x in t.get('/api/courses/').data], [c['id']])
        self.assertEqual(t.get('/api/courses/%d/' % c['id']).data['policies'], 'Late work loses 10%.')

        changed = course(title='  Renamed  ', journeys=[{'title': 'Only one', 'chapters': ['save-point-build-a-game']}])
        r = t.put('/api/courses/%d/' % c['id'], changed, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data['title'], 'Renamed')
        self.assertEqual(len(r.data['journeys']), 1)

        self.assertEqual(t.delete('/api/courses/%d/' % c['id']).status_code, 204)
        self.assertEqual(t.get('/api/courses/').data, [])

    def test_another_teacher_sees_nothing(self):
        a = self.teacher('a@school.example', with_key=False)
        b = self.teacher('b@school.example', with_key=False)
        cid = a.post('/api/courses/', course(), format='json').data['id']
        self.assertEqual(b.get('/api/courses/').data, [])
        for call in (b.get, b.delete):
            self.assertEqual(call('/api/courses/%d/' % cid).status_code, 404)
        self.assertEqual(b.put('/api/courses/%d/' % cid, course(), format='json').status_code, 404)
        self.assertEqual(a.get('/api/courses/%d/' % cid).status_code, 200)

    def test_needs_sign_in(self):
        self.assertEqual(self.anon.get('/api/courses/').status_code, 401)
        self.assertEqual(self.anon.post('/api/courses/', course(), format='json').status_code, 401)

    def test_refuses_bad_shapes(self):
        t = self.teacher('a@school.example', with_key=False)
        cases = [
            course(title='   '),
            course(title='x' * 121),
            course(overview=['not', 'text']),
            course(subject='Not A Slug'),
            course(journeys='home-networks'),
            course(journeys=[{'title': 'A', 'chapters': ['../../etc/passwd']}]),
            course(journeys=[{'title': 'A', 'chapters': [{'chapter': 'ok-slug', 'beat': 'x' * 301}]}]),
            course(journeys=[{'title': 'A', 'chapters': [{'chapter': 'ok-slug'}] * 41}]),
            course(journeys=[{'title': 'A', 'chapters': []}] * 31),
            course(journeys=[{'title': 7}]),
        ]
        for body in cases:
            r = t.post('/api/courses/', body, format='json')
            self.assertEqual(r.status_code, 400, (body, r.content))
            self.assertIn('detail', r.data)
        self.assertEqual(t.get('/api/courses/').data, [])

    def test_repeated_journey_ids_are_fixed(self):
        t = self.teacher('a@school.example', with_key=False)
        r = t.post('/api/courses/', course(journeys=[{'id': 'same', 'title': 'A'}, {'id': 'same', 'title': 'B'}]), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        ids = [j['id'] for j in r.data['journeys']]
        self.assertEqual(len(set(ids)), 2)

    @override_settings(MAX_COURSES_PER_TEACHER=2)
    def test_course_limit(self):
        t = self.teacher('a@school.example', with_key=False)
        for _ in range(2):
            self.assertEqual(t.post('/api/courses/', course(), format='json').status_code, 201)
        self.assertEqual(t.post('/api/courses/', course(), format='json').status_code, 409)

    def test_deleting_the_account_deletes_its_courses(self):
        from courses.models import Course
        t = self.teacher('a@school.example', with_key=False)
        t.post('/api/courses/', course(), format='json')
        r = t.delete('/api/auth/me/', {'password': 'correct horse battery staple'}, format='json')
        self.assertIn(r.status_code, (200, 204), r.content)
        self.assertEqual(Course.objects.count(), 0)

    def test_other_sites_cannot_write(self):
        t = self.teacher('a@school.example', with_key=False)
        r = t.post('/api/courses/', course(), format='json', HTTP_ORIGIN='https://evil.example')
        self.assertEqual(r.status_code, 403)
        r = t.post('/api/courses/', course(), format='json', HTTP_ORIGIN=SITE)
        self.assertEqual(r.status_code, 201)
