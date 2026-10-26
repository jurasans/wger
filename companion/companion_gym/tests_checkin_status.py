# -*- coding: utf-8 -*-

# S-157 - roster and member-page check-in statuses: counts, opt-outs, inactive items, bi-weekly due, scoping, roles.
import datetime
from datetime import timedelta

from django.utils import timezone

from wger.companion_settings.models import CompanionUserSettings
from wger.measurements.models import Category, Measurement

from .models import GymCheckInItem, MemberItemOptOut
from .tests import GymConfigApiTestCase, _user

ROSTER = '/api/v2/trainer/roster/checkins/'


def _log(user, name, days_ago=0, unit='x'):
    category, _ = Category.objects.get_or_create(user=user, name=name, defaults={'unit': unit})
    Measurement.objects.create(category=category, value=5, date=timezone.now() - timedelta(days=days_ago, hours=0))


def _log_weight(user, days_ago=0):
    category = Category.get_or_create_body_weight(user, unit='kg')
    Measurement.objects.create(category=category, value=80, date=timezone.now() - timedelta(days=days_ago))


class CheckInStatusTestCase(GymConfigApiTestCase):
    def row(self, user, who=None):
        rows = self.as_user(user).get(ROSTER).data['members']
        return next(r for r in rows if r['id'] == (who or self.member).id)

    def custom(self, **kwargs):
        return GymCheckInItem.objects.create(gym=self.gym, kind='daily', name='Mood', value_type='scale_1_5', **kwargs)

    def test_counts_todays_defaults_and_custom_items_without_values(self):
        self.custom()
        assert self.row(self.trainer)['daily'] == {'answered': 0, 'total': 3}
        _log_weight(self.member)
        _log(self.member, 'Mood')
        assert self.row(self.trainer)['daily'] == {'answered': 2, 'total': 3}
        _log(self.member, 'Sleep Hours')
        assert self.row(self.manager)['daily'] == {'answered': 3, 'total': 3}
        assert 'value' not in str(self.as_user(self.trainer).get(ROSTER).data)

    def test_yesterdays_answers_do_not_count_today(self):
        _log_weight(self.member, days_ago=1)
        assert self.row(self.trainer)['daily'] == {'answered': 0, 'total': 2}

    def test_opted_out_and_inactive_items_leave_the_totals(self):
        mood = self.custom()
        self.custom(active=False)
        MemberItemOptOut.objects.create(item=mood, user=self.member)
        assert self.row(self.trainer)['daily']['total'] == 2
        self.as_user(self.trainer).get('/api/v2/gym/checkin-items/')
        GymCheckInItem.objects.filter(gym=self.gym, default_key='sleep').update(active=False)
        assert self.row(self.trainer)['daily']['total'] == 1

    def test_biweekly_is_due_when_never_or_fourteen_days_old(self):
        assert self.row(self.trainer)['biweekly'] == {'last': None, 'days_since': None, 'due': True, 'next_due': None, 'days_until': None}
        _log(self.member, 'Chest', days_ago=13)
        assert self.row(self.trainer)['biweekly']['due'] is False
        assert self.row(self.trainer)['biweekly']['days_until'] == 1
        Measurement.objects.all().delete()
        _log(self.member, 'Chest', days_ago=15)
        _log(self.member, 'Sleep Hours', days_ago=0)
        biweekly = self.row(self.trainer)['biweekly']
        assert biweekly['due'] is True and biweekly['days_since'] == 15
        assert biweekly['days_until'] == -1

    def test_hiding_the_card_postpones_the_next_due_date_like_the_members_own_app(self):
        _log(self.member, 'Chest', days_ago=20)
        assert self.row(self.trainer)['biweekly']['due'] is True
        prompted = datetime.date.today() - datetime.timedelta(days=2)
        CompanionUserSettings.objects.create(user=self.member, data={'biweeklyPromptedOn': prompted.isoformat()})
        biweekly = self.row(self.trainer)['biweekly']
        assert biweekly['due'] is False and biweekly['days_until'] == 12
        assert biweekly['next_due'] == (prompted + datetime.timedelta(days=14)).isoformat()
        assert biweekly['last'] is not None and biweekly['days_since'] == 20

    def test_an_older_prompt_than_the_last_measurement_changes_nothing_and_a_bad_value_is_ignored(self):
        _log(self.member, 'Chest', days_ago=3)
        CompanionUserSettings.objects.create(user=self.member, data={'biweeklyPromptedOn': (datetime.date.today() - datetime.timedelta(days=30)).isoformat()})
        assert self.row(self.trainer)['biweekly']['days_until'] == 11
        CompanionUserSettings.objects.filter(user=self.member).update(data={'biweeklyPromptedOn': 'not a date'})
        assert self.row(self.trainer)['biweekly']['days_until'] == 11

    def test_a_prompt_with_no_measurement_still_sets_a_due_date(self):
        prompted = datetime.date.today() - datetime.timedelta(days=5)
        CompanionUserSettings.objects.create(user=self.member, data={'biweeklyPromptedOn': prompted.isoformat()})
        biweekly = self.row(self.trainer)['biweekly']
        assert biweekly['last'] is None and biweekly['due'] is False and biweekly['days_until'] == 9

    def test_biweekly_is_null_when_the_member_opted_out_of_it(self):
        self.as_user(self.trainer).get('/api/v2/gym/checkin-items/')
        item = GymCheckInItem.objects.get(gym=self.gym, default_key='body_measurements')
        MemberItemOptOut.objects.create(item=item, user=self.member)
        assert self.row(self.trainer)['biweekly'] is None

    def test_only_this_gyms_plain_members_are_listed_and_members_are_refused(self):
        other = _user('stranger', self.other_gym)
        ids = [r['id'] for r in self.as_user(self.trainer).get(ROSTER).data['members']]
        assert self.member.id in ids and other.id not in ids and self.outsider_manager.id not in ids
        assert self.as_user(self.member).get(ROSTER).status_code == 403

    def test_detail_gives_item_by_item_days_and_is_gym_scoped(self):
        self.custom()
        _log_weight(self.member)
        _log_weight(self.member, days_ago=2)
        _log(self.member, 'Mood', days_ago=6)
        _log(self.member, 'Left Calf', days_ago=3)
        url = f'/api/v2/trainer/members/{self.member.id}/checkins/'
        data = self.as_user(self.trainer).get(url).data
        by_name = {d['name']: d['days'] for d in data['daily']}
        assert len(data['dates']) == 7 and data['dates'][-1] == data['today']
        assert by_name['Weight'] == [False, False, False, False, True, False, True]
        assert by_name['Mood'][0] is True and sum(by_name['Mood']) == 1
        assert by_name['Sleep Hours'] == [False] * 7
        body = next(b for b in data['biweekly'] if b['default_key'] == 'body_measurements')
        assert body['days_since'] == 3 and body['due'] is False
        assert body['days_until'] == 11 and body['next_due'] == (datetime.date.fromisoformat(data['today']) + datetime.timedelta(days=11)).isoformat()
        outsider = _user('stranger', self.other_gym)
        assert self.as_user(self.trainer).get(f'/api/v2/trainer/members/{outsider.id}/checkins/').status_code == 404
        assert self.as_user(self.member).get(url).status_code == 404
