# -*- coding: utf-8 -*-

# S-151 - member records: permissions (trainer vs manager vs other gym vs member), upload validation, scoping, audit.
import datetime
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone

from wger.gym.models import Contract, ContractOption, ContractType, UserDocument

from .models import MemberAuditEntry
from .tests import GymConfigApiTestCase, _user

PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 32
MEMBERS = '/api/v2/trainer/members/'


def png(name='scan.png', content=PNG):
    return SimpleUploadedFile(name, content, content_type='image/png')


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class MemberRecordsTestCase(GymConfigApiTestCase):
    def url(self, *parts):
        return MEMBERS + f'{self.member.id}/' + '/'.join(str(p) for p in parts) + '/'

    def upload(self, user, file=None, **extra):
        return self.as_user(user).post(self.url('documents'), {'document': file or png(), **extra}, format='multipart')

    def test_notes_are_staff_only_and_scoped_to_the_gym(self):
        added = self.as_user(self.trainer).post(self.url('notes'), {'note': 'Knee injury'}, format='json')
        assert added.status_code == 201 and added.data['author'] == 'trainer'
        assert self.as_user(self.manager).get(self.url('notes')).data[0]['note'] == 'Knee injury'
        assert self.as_user(self.member).get(self.url('notes')).status_code == 404
        assert self.as_user(self.outsider_manager).get(self.url('notes')).status_code == 404
        assert self.as_user(self.trainer).post(self.url('notes'), {'note': '  '}, format='json').status_code == 400

    def test_notes_can_be_edited_and_deleted_by_any_staff_and_are_audited(self):
        note_id = self.as_user(self.trainer).post(self.url('notes'), {'note': 'a'}, format='json').data['id']
        edited = self.as_user(self.manager).patch(self.url('notes', note_id), {'note': 'b'}, format='json')
        assert edited.data['note'] == 'b'
        assert self.as_user(self.trainer).delete(self.url('notes', note_id)).status_code == 204
        assert list(MemberAuditEntry.objects.order_by('id').values_list('action', flat=True)) == [
            'note_add',
            'note_edit',
            'note_delete',
        ]

    def test_a_trainer_cannot_open_records_of_another_staff_member(self):
        assert self.as_user(self.trainer).get(f'{MEMBERS}{self.manager.id}/notes/').status_code == 404
        assert self.as_user(self.manager).get(f'{MEMBERS}{self.trainer.id}/notes/').status_code == 200

    def test_upload_stores_a_png_staff_only_by_default_and_downloads_it_back(self):
        res = self.upload(self.trainer, name='ID card')
        assert res.status_code == 201
        assert res.data['name'] == 'ID card' and res.data['visible_to_member'] is False
        doc_id = res.data['id']
        download = self.as_user(self.trainer).get(self.url('documents', doc_id, 'download'))
        assert download.status_code == 200
        assert b''.join(download.streaming_content) == PNG
        assert download['Content-Type'] == 'image/png' and download['X-Content-Type-Options'] == 'nosniff'
        assert self.as_user(self.outsider_manager).get(self.url('documents', doc_id, 'download')).status_code == 404
        assert self.as_user(self.member).get(self.url('documents', doc_id, 'download')).status_code == 404

    def test_upload_rejects_wrong_type_spoofed_content_empty_and_oversize(self):
        for file in (
            SimpleUploadedFile('a.exe', b'MZ0000000'),
            SimpleUploadedFile('a.png', b'%PDF-1.4 not really a png'),
            SimpleUploadedFile('a.pdf', PNG),
            SimpleUploadedFile('a.png', b''),
        ):
            assert self.upload(self.trainer, file).status_code == 400
        too_big = SimpleUploadedFile('big.pdf', b'%PDF-' + b'0' * (10 * 1024 * 1024))
        res = self.upload(self.trainer, too_big)
        assert res.status_code == 400 and res.data['errors']['document'] == 'too_large'
        assert not UserDocument.objects.exists()

    def test_members_cannot_upload_and_a_pdf_is_accepted(self):
        assert self.upload(self.member).status_code == 404
        assert self.upload(self.trainer, SimpleUploadedFile('c.pdf', b'%PDF-1.4 ok')).status_code == 201

    def test_the_visible_flag_decides_what_the_member_can_read(self):
        hidden = self.upload(self.trainer, name='hidden').data['id']
        shown = self.upload(self.trainer, name='shown', visible_to_member='true').data['id']
        mine = self.as_user(self.member).get('/api/v2/member/documents/')
        assert [d['id'] for d in mine.data] == [shown]
        assert self.as_user(self.member).get(f'/api/v2/member/documents/{hidden}/download/').status_code == 404
        assert self.as_user(self.member).get(f'/api/v2/member/documents/{shown}/download/').status_code == 200
        flipped = self.as_user(self.trainer).patch(self.url('documents', hidden), {'visible_to_member': True}, format='json')
        assert flipped.data['visible_to_member'] is True
        assert len(self.as_user(self.member).get('/api/v2/member/documents/').data) == 2
        other = _user('other_member', self.gym)
        assert self.as_user(other).get('/api/v2/member/documents/').data == []
        assert self.as_user(other).get(f'/api/v2/member/documents/{shown}/download/').status_code == 404

    def test_deleting_a_document_removes_row_and_file_and_is_audited(self):
        doc_id = self.upload(self.trainer).data['id']
        path = UserDocument.objects.get(pk=doc_id).document.path
        assert self.as_user(self.trainer).delete(self.url('documents', doc_id)).status_code == 204
        assert not UserDocument.objects.exists()
        import os

        assert not os.path.exists(path)
        assert MemberAuditEntry.objects.filter(action='doc_delete').exists()

    def test_contracts_are_managers_only(self):
        assert self.as_user(self.trainer).get(self.url('contracts')).status_code == 403
        assert self.as_user(self.trainer).post(self.url('contracts'), {'amount': '10'}, format='json').status_code == 403
        assert self.as_user(self.member).get(self.url('contracts')).status_code == 403
        assert self.as_user(self.outsider_manager).get(self.url('contracts')).status_code == 404

    def test_a_manager_creates_edits_and_deletes_a_contract_with_type_and_options(self):
        ctype = ContractType.objects.create(gym=self.gym, name='Regular')
        option = ContractOption.objects.create(gym=self.gym, name='Cash')
        body = {
            'contract_type': ctype.id,
            'options': [option.id],
            'amount': '49.90',
            'payment': '3',
            'date_start': '2026-01-01',
            'date_end': '2026-12-31',
            'email': 'm@example.com',
            'note': 'first year',
        }
        created = self.as_user(self.manager).post(self.url('contracts'), body, format='json')
        assert created.status_code == 201
        assert created.data['amount'] == '49.90' and created.data['options'] == [option.id]
        cid = created.data['id']
        assert Contract.objects.get(pk=cid).user == self.manager
        patched = self.as_user(self.manager).patch(self.url('contracts', cid), {'is_active': False, 'options': []}, format='json')
        assert patched.data['is_active'] is False and patched.data['options'] == []
        assert self.as_user(self.manager).delete(self.url('contracts', cid)).status_code == 204
        assert [a for a in MemberAuditEntry.objects.order_by('id').values_list('action', flat=True)] == [
            'contract_add',
            'contract_edit',
            'contract_delete',
        ]

    def test_contract_validation_and_foreign_gym_references_are_rejected(self):
        foreign_type = ContractType.objects.create(gym=self.other_gym, name='Theirs')
        foreign_option = ContractOption.objects.create(gym=self.other_gym, name='Theirs')
        client = self.as_user(self.manager)
        for body, field in (
            ({'amount': '-1'}, 'amount'),
            ({'amount': 'abc'}, 'amount'),
            ({'amount': '1.234'}, 'amount'),
            ({'payment': '9'}, 'payment'),
            ({'date_start': '2026-13-01'}, 'date_start'),
            ({'date_start': '2026-05-02', 'date_end': '2026-05-01'}, 'date_end'),
            ({'email': 'nope'}, 'email'),
            ({'zip_code': '1' * 11}, 'zip_code'),
            ({'contract_type': foreign_type.id}, 'contract_type'),
            ({'options': [foreign_option.id]}, 'options'),
        ):
            res = client.post(self.url('contracts'), body, format='json')
            assert res.status_code == 400 and field in res.data['errors'], body
        assert not Contract.objects.exists()

    def test_types_and_options_are_manager_managed_and_gym_scoped(self):
        for base in ('contract-types', 'contract-options'):
            url = f'/api/v2/gym/{base}/'
            assert self.as_user(self.trainer).get(url).status_code == 403
            made = self.as_user(self.manager).post(url, {'name': 'Gold', 'description': 'x'}, format='json')
            assert made.status_code == 201
            assert self.as_user(self.manager).post(url, {'name': 'gold'}, format='json').status_code == 400
            assert self.as_user(self.manager).post(url, {'name': 'n' * 26}, format='json').status_code == 400
            assert self.as_user(self.outsider_manager).get(url).data == []
            item = f'{url}{made.data["id"]}/'
            assert self.as_user(self.outsider_manager).patch(item, {'name': 'x'}, format='json').status_code == 404
            assert self.as_user(self.manager).patch(item, {'name': 'Platinum'}, format='json').data['name'] == 'Platinum'
            assert self.as_user(self.trainer).delete(item).status_code == 403
            assert self.as_user(self.manager).delete(item).status_code == 204

    def test_a_contract_type_in_use_cannot_be_deleted(self):
        ctype = ContractType.objects.create(gym=self.gym, name='Regular')
        Contract.objects.create(user=self.manager, member=self.member, contract_type=ctype)
        res = self.as_user(self.manager).delete(f'/api/v2/gym/contract-types/{ctype.id}/')
        assert res.status_code == 400 and Contract.objects.exists()

    def test_contracts_ending_lists_active_contracts_within_thirty_days(self):
        today = timezone.localdate()

        def contract(member, days, active=True):
            return Contract.objects.create(
                user=self.manager, member=member, date_end=today + datetime.timedelta(days=days), is_active=active
            )

        soon_member = self.member
        far_member = _user('far', self.gym)
        stranger = _user('stranger', self.other_gym)
        contract(soon_member, 29)
        contract(soon_member, 3)
        contract(far_member, 90)
        contract(stranger, 5)
        ended_inactive = _user('ended', self.gym)
        contract(ended_inactive, -10, active=False)
        res = self.as_user(self.manager).get(MEMBERS + 'contracts-ending/')
        assert [(r['member'], str(r['date_end'])) for r in res.data] == [(soon_member.id, str(today + datetime.timedelta(days=3)))]
        assert self.as_user(self.trainer).get(MEMBERS + 'contracts-ending/').status_code == 403

    def test_records_survive_deactivation_and_go_with_a_hard_delete(self):
        self.as_user(self.trainer).post(self.url('notes'), {'note': 'keep'}, format='json')
        doc_id = self.upload(self.trainer).data['id']
        path = UserDocument.objects.get(pk=doc_id).document.path
        self.as_user(self.trainer).post(self.url('active'), {'active': False}, format='json')
        assert self.as_user(self.trainer).get(self.url('notes')).data[0]['note'] == 'keep'
        res = self.as_user(self.manager).delete(f'{MEMBERS}{self.member.id}/', {'confirm_username': 'member'}, format='json')
        assert res.status_code == 204
        assert not UserDocument.objects.exists()
        import os

        assert not os.path.exists(path)
