# -*- coding: utf-8 -*-

# S-170 - trainer comments on a member's session, the member's own list and read marks, and the push.
from datetime import timedelta
from unittest import mock

from django.utils import timezone

from wger.manager.models import WorkoutSession

from .models import SessionComment
from .tests import GymConfigApiTestCase

URL = '/api/v2/trainer/members/{}/sessions/{}/comments/'


class SessionCommentTest(GymConfigApiTestCase):
    def setUp(self):
        super().setUp()
        start = timezone.now() - timedelta(days=1)
        self.session = WorkoutSession.objects.create(user=self.member, datetime_start=start, datetime_end=start + timedelta(hours=1))

    def comment(self, user, text='Nice depth on the squats', session=None, member=None):
        return self.as_user(user).post(URL.format((member or self.member).id, (session or self.session).pk), {'text': text}, format='json')

    def test_a_trainer_comments_and_the_member_pushes_and_reads_it(self):
        with mock.patch('wger.companion_push.service.notify_later') as notify:
            res = self.comment(self.trainer)
        assert res.status_code == 201 and res.data['text'] == 'Nice depth on the squats' and res.data['read'] is False
        notify.assert_called_once()
        assert notify.call_args.args[0] == self.member and notify.call_args.args[1] == 'session_comment'

        mine = self.as_user(self.member).get('/api/v2/companion/session-comments/').data
        assert [c['text'] for c in mine] == ['Nice depth on the squats'] and mine[0]['session'] == str(self.session.pk)
        thread = self.as_user(self.trainer).get(URL.format(self.member.id, self.session.pk)).data
        assert len(thread) == 1

    def test_several_comments_form_a_thread_and_reading_marks_them(self):
        self.comment(self.trainer, 'One')
        self.comment(self.manager, 'Two')
        client = self.as_user(self.member)
        assert len(client.get('/api/v2/companion/session-comments/').data) == 2
        first = SessionComment.objects.order_by('created_at').first()
        assert client.post('/api/v2/companion/session-comments/read/', {'ids': [first.id]}, format='json').data == {'marked': 1}
        assert client.post('/api/v2/companion/session-comments/read/', {}, format='json').data == {'marked': 1}
        assert all(c['read'] for c in client.get('/api/v2/companion/session-comments/').data)

    def test_only_trainers_of_the_same_gym_for_that_members_own_session(self):
        assert self.comment(self.member).status_code == 403
        assert self.comment(self.outsider_manager).status_code == 404
        other = WorkoutSession.objects.create(user=self.trainer, datetime_start=timezone.now())
        assert self.comment(self.trainer, session=other).status_code == 404
        assert not SessionComment.objects.exists()

    def test_empty_and_overlong_text_is_rejected(self):
        assert self.comment(self.trainer, '  ').status_code == 400
        assert self.comment(self.trainer, 'x' * 1001).status_code == 400
        assert self.as_user(self.member).post('/api/v2/companion/session-comments/read/', {'ids': 'all'}, format='json').status_code == 400

    def test_a_member_only_sees_comments_on_their_own_sessions(self):
        self.comment(self.trainer)
        assert self.as_user(self.trainer).get('/api/v2/companion/session-comments/').data == []
