# -*- coding: utf-8 -*-

# wger-companion S-151 - staff-only records on a roster member: admin notes, documents and contracts, plus the gym's
# contract types and options. Additive JSON endpoints over wger's existing gym models (never its views). A member's
# records are reachable only through _manageable (own gym, role limits as S-150); contracts and their lists are
# managers only. A document is staff-only unless flagged visible to the member.
import datetime
import mimetypes
import os
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from wger.gym.models import AdminUserNote, Contract, ContractOption, ContractType, UserDocument

from .member_admin_views import _audit, _manageable
from .models import DocumentVisibility
from .views import _gym_id, _is_manager

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ENDING_SOON_DAYS = 30
SIGNATURES = {
    '.pdf': (b'%PDF-',),
    '.png': (b'\x89PNG\r\n\x1a\n',),
    '.jpg': (b'\xff\xd8\xff',),
    '.jpeg': (b'\xff\xd8\xff',),
}
CONTRACT_TEXT_LIMITS = {'zip_code': 10, 'city': 30, 'street': 30, 'phone': 20, 'profession': 50}


def _bad(errors):
    return Response({'errors': errors}, status=status.HTTP_400_BAD_REQUEST)


def _note_json(note):
    return {
        'id': note.id,
        'note': note.note,
        'author': note.user.username,
        'created': note.timestamp_created,
        'edited': note.timestamp_edited,
    }


def _document_json(doc):
    visibility = getattr(doc, 'companion_visibility', None)
    return {
        'id': doc.id,
        'name': doc.name or doc.original_name,
        'original_name': doc.original_name,
        'note': doc.note or '',
        'size': doc.document.size if doc.document else 0,
        'visible_to_member': bool(visibility and visibility.visible_to_member),
        'author': doc.user.username,
        'created': doc.timestamp_created,
    }


def _contract_json(c):
    return {
        'id': c.id,
        'contract_type': c.contract_type_id,
        'options': sorted(c.options.values_list('id', flat=True)),
        'amount': str(c.amount),
        'payment': c.payment,
        'is_active': c.is_active,
        'date_start': c.date_start,
        'date_end': c.date_end,
        'email': c.email or '',
        'zip_code': c.zip_code or '',
        'city': c.city or '',
        'street': c.street or '',
        'phone': c.phone or '',
        'profession': c.profession or '',
        'note': c.note or '',
        'created': c.timestamp_created,
        'edited': c.timestamp_edited,
    }


def _list_item_json(obj):
    return {'id': obj.id, 'name': obj.name, 'description': obj.description or ''}


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def member_notes(request, user_id):
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    if request.method == 'GET':
        notes = AdminUserNote.objects.filter(member=member).select_related('user')
        return Response([_note_json(n) for n in notes])
    text = str(request.data.get('note') or '').strip()
    if not text:
        return _bad({'note': 'required'})
    note = AdminUserNote.objects.create(user=request.user, member=member, note=text)
    _audit(request, member.username, 'note_add')
    return Response(_note_json(note), status=status.HTTP_201_CREATED)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def member_note_detail(request, user_id, note_id):
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    note = get_object_or_404(AdminUserNote.objects.select_related('user'), pk=note_id, member=member)
    if request.method == 'DELETE':
        note.delete()
        _audit(request, member.username, 'note_delete')
        return Response(status=status.HTTP_204_NO_CONTENT)
    text = str(request.data.get('note') or '').strip()
    if not text:
        return _bad({'note': 'required'})
    note.note = text
    note.save()
    _audit(request, member.username, 'note_edit')
    return Response(_note_json(note))


def _validate_upload(upload):
    """Extension, size and leading bytes must agree on PDF/JPEG/PNG; the client-sent content type is never trusted."""
    if upload is None:
        return 'required'
    if upload.size > MAX_UPLOAD_BYTES:
        return 'too_large'
    if upload.size == 0:
        return 'empty'
    signatures = SIGNATURES.get(os.path.splitext(upload.name)[1].lower())
    if not signatures:
        return 'bad_type'
    head = upload.read(8)
    upload.seek(0)
    if not any(head.startswith(s) for s in signatures):
        return 'bad_type'
    return None


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def member_documents(request, user_id):
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    if request.method == 'GET':
        docs = UserDocument.objects.filter(member=member).select_related('user', 'companion_visibility')
        return Response([_document_json(d) for d in docs])

    upload = request.FILES.get('document')
    error = _validate_upload(upload)
    if error:
        return _bad({'document': error})
    name = str(request.data.get('name') or '').strip()
    if len(name) > 60:
        return _bad({'name': 'too_long'})
    original = os.path.basename(upload.name)[-128:]
    with transaction.atomic():
        doc = UserDocument.objects.create(
            user=request.user,
            member=member,
            document=upload,
            original_name=original,
            name=name or original[:60],
            note=str(request.data.get('note') or '').strip() or None,
        )
        DocumentVisibility.objects.create(
            document=doc, visible_to_member=str(request.data.get('visible_to_member')).lower() in ('true', '1')
        )
        _audit(request, member.username, 'doc_upload', doc.name)
    doc = UserDocument.objects.select_related('user', 'companion_visibility').get(pk=doc.pk)
    return Response(_document_json(doc), status=status.HTTP_201_CREATED)


def _remove_file(doc):
    if doc.document:
        doc.document.delete(save=False)


def remove_member_files(member):
    """Called before a hard delete: the rows cascade, the files on disk would not."""
    for doc in UserDocument.objects.filter(member=member):
        _remove_file(doc)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
@parser_classes([JSONParser])
def member_document_detail(request, user_id, doc_id):
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    doc = get_object_or_404(UserDocument.objects.select_related('user'), pk=doc_id, member=member)
    if request.method == 'DELETE':
        name = doc.name
        _remove_file(doc)
        doc.delete()
        _audit(request, member.username, 'doc_delete', name)
        return Response(status=status.HTTP_204_NO_CONTENT)
    if 'name' in request.data:
        name = str(request.data.get('name') or '').strip()
        if len(name) > 60:
            return _bad({'name': 'too_long'})
        doc.name = name or doc.original_name[:60]
    if 'note' in request.data:
        doc.note = str(request.data.get('note') or '').strip() or None
    doc.save()
    if 'visible_to_member' in request.data:
        DocumentVisibility.objects.update_or_create(
            document=doc, defaults={'visible_to_member': bool(request.data.get('visible_to_member'))}
        )
    _audit(request, member.username, 'doc_edit', doc.name)
    doc = UserDocument.objects.select_related('user', 'companion_visibility').get(pk=doc.pk)
    return Response(_document_json(doc))


def _file_response(doc):
    ext = os.path.splitext(doc.original_name)[1].lower()
    content_type = mimetypes.types_map.get(ext, 'application/octet-stream')
    response = FileResponse(
        doc.document.open('rb'), content_type=content_type, as_attachment=True, filename=doc.original_name
    )
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def member_document_download(request, user_id, doc_id):
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    doc = get_object_or_404(UserDocument, pk=doc_id, member=member)
    _audit(request, member.username, 'doc_download', doc.name)
    return _file_response(doc)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def own_documents(request):
    docs = UserDocument.objects.filter(
        member=request.user, companion_visibility__visible_to_member=True
    ).select_related('user', 'companion_visibility')
    return Response([_document_json(d) for d in docs])


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def own_document_download(request, doc_id):
    doc = get_object_or_404(UserDocument, pk=doc_id, member=request.user, companion_visibility__visible_to_member=True)
    return _file_response(doc)


def _clean_contract(request, data):
    gym_id = _gym_id(request)
    errors = {}
    fields = {}
    if 'contract_type' in data:
        type_id = data.get('contract_type')
        if type_id in (None, ''):
            fields['contract_type'] = None
        elif str(type_id).isdigit() and ContractType.objects.filter(pk=type_id, gym_id=gym_id).exists():
            fields['contract_type_id'] = int(type_id)
        else:
            errors['contract_type'] = 'invalid'
    options = None
    if 'options' in data:
        ids = data.get('options') or []
        if not all(str(i).isdigit() for i in ids):
            errors['options'] = 'invalid'
        else:
            wanted = {int(i) for i in ids}
            options = list(ContractOption.objects.filter(pk__in=wanted, gym_id=gym_id))
            if len(options) != len(wanted):
                errors['options'] = 'invalid'
    if 'amount' in data:
        try:
            amount = Decimal(str(data.get('amount')))
            if not amount.is_finite() or amount < 0 or amount >= Decimal(10) ** 10 or amount.as_tuple().exponent < -2:
                raise InvalidOperation
            fields['amount'] = amount
        except InvalidOperation:
            errors['amount'] = 'invalid'
    if 'payment' in data:
        if str(data.get('payment')) in dict(Contract.AMOUNT_TYPE):
            fields['payment'] = str(data.get('payment'))
        else:
            errors['payment'] = 'invalid'
    if 'is_active' in data:
        fields['is_active'] = bool(data.get('is_active'))
    for key in ('date_start', 'date_end'):
        if key in data:
            raw = data.get(key)
            if raw in (None, ''):
                fields[key] = None
            else:
                try:
                    fields[key] = datetime.date.fromisoformat(str(raw))
                except ValueError:
                    errors[key] = 'invalid'
    if 'email' in data:
        email = str(data.get('email') or '').strip()
        try:
            if email:
                validate_email(email)
        except ValidationError:
            errors['email'] = 'invalid'
        fields['email'] = email or None
    for key, limit in CONTRACT_TEXT_LIMITS.items():
        if key in data:
            value = str(data.get(key) or '').strip()
            if len(value) > limit:
                errors[key] = 'too_long'
            fields[key] = value or None
    if 'note' in data:
        fields['note'] = str(data.get('note') or '').strip() or None
    return fields, options, errors


def _check_dates(fields, instance=None):
    start = fields.get('date_start', instance.date_start if instance else None)
    end = fields.get('date_end', instance.date_end if instance else None)
    return {'date_end': 'before_start'} if start and end and end < start else {}


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def member_contracts(request, user_id):
    if not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    if request.method == 'GET':
        contracts = Contract.objects.filter(member=member).prefetch_related('options')
        return Response([_contract_json(c) for c in contracts])
    fields, options, errors = _clean_contract(request, request.data)
    errors.update(_check_dates(fields))
    if errors:
        return _bad(errors)
    with transaction.atomic():
        contract = Contract.objects.create(user=request.user, member=member, **fields)
        if options:
            contract.options.set(options)
        _audit(request, member.username, 'contract_add')
    return Response(_contract_json(contract), status=status.HTTP_201_CREATED)


@api_view(['PATCH', 'DELETE'])
@permission_classes([IsAuthenticated])
def member_contract_detail(request, user_id, contract_id):
    if not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    member = _manageable(request, user_id)
    if member is None:
        return Response(status=status.HTTP_404_NOT_FOUND)
    contract = get_object_or_404(Contract, pk=contract_id, member=member)
    if request.method == 'DELETE':
        contract.delete()
        _audit(request, member.username, 'contract_delete')
        return Response(status=status.HTTP_204_NO_CONTENT)
    fields, options, errors = _clean_contract(request, request.data)
    errors.update(_check_dates(fields, contract))
    if errors:
        return _bad(errors)
    with transaction.atomic():
        for key, value in fields.items():
            setattr(contract, key, value)
        contract.save()
        if options is not None:
            contract.options.set(options)
        _audit(request, member.username, 'contract_edit')
    return Response(_contract_json(contract))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def contracts_ending(request):
    """Members whose active contract ends within the next 30 days (or already ended yet is still marked active), with
    the soonest end date, for the roster badge. Managers only, like contracts themselves."""
    gym_id = _gym_id(request)
    if not gym_id or not _is_manager(request.user):
        return Response(status=status.HTTP_403_FORBIDDEN)
    limit = timezone.localdate() + datetime.timedelta(days=ENDING_SOON_DAYS)
    soonest = {}
    rows = Contract.objects.filter(
        member__userprofile__gym_id=gym_id, is_active=True, date_end__isnull=False, date_end__lte=limit
    ).values_list('member_id', 'date_end')
    for member_id, end in rows:
        if member_id not in soonest or end < soonest[member_id]:
            soonest[member_id] = end
    return Response([{'member': m, 'date_end': d} for m, d in soonest.items()])


def _gym_rows(request, model):
    gym_id = _gym_id(request)
    if not gym_id or not _is_manager(request.user):
        return None
    return model.objects.filter(gym_id=gym_id)


def _list_views(model, label):
    def collection(request):
        rows = _gym_rows(request, model)
        if rows is None:
            return Response(status=status.HTTP_403_FORBIDDEN)
        if request.method == 'GET':
            return Response([_list_item_json(o) for o in rows])
        name = str(request.data.get('name') or '').strip()
        if not name or len(name) > 25:
            return _bad({'name': 'invalid'})
        if rows.filter(name__iexact=name).exists():
            return _bad({'name': 'taken'})
        obj = model.objects.create(
            gym_id=_gym_id(request), name=name, description=str(request.data.get('description') or '').strip() or None
        )
        _audit(request, '', f'{label}_add', name)
        return Response(_list_item_json(obj), status=status.HTTP_201_CREATED)

    def detail(request, item_id):
        rows = _gym_rows(request, model)
        if rows is None:
            return Response(status=status.HTTP_403_FORBIDDEN)
        obj = get_object_or_404(rows, pk=item_id)
        if request.method == 'DELETE':
            if model is ContractType and Contract.objects.filter(contract_type=obj).exists():
                return _bad({'name': 'in_use'})
            name = obj.name
            obj.delete()
            _audit(request, '', f'{label}_delete', name)
            return Response(status=status.HTTP_204_NO_CONTENT)
        if 'name' in request.data:
            name = str(request.data.get('name') or '').strip()
            if not name or len(name) > 25:
                return _bad({'name': 'invalid'})
            if rows.exclude(pk=obj.pk).filter(name__iexact=name).exists():
                return _bad({'name': 'taken'})
            obj.name = name
        if 'description' in request.data:
            obj.description = str(request.data.get('description') or '').strip() or None
        obj.save()
        _audit(request, '', f'{label}_edit', obj.name)
        return Response(_list_item_json(obj))

    collection.__name__ = f'{label}_collection'
    detail.__name__ = f'{label}_detail'
    return (
        api_view(['GET', 'POST'])(permission_classes([IsAuthenticated])(collection)),
        api_view(['PATCH', 'DELETE'])(permission_classes([IsAuthenticated])(detail)),
    )


contract_types, contract_type_detail = _list_views(ContractType, 'ctype')
contract_options, contract_option_detail = _list_views(ContractOption, 'copt')
