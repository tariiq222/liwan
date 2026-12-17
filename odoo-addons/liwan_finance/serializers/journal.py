# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .common import dump_ref
from .parsing import (
    parse_bool,
    parse_id,
    parse_text,
    reject_unknown,
    require_keys,
    require_nonempty,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.account_payment_cheque import CHEQUE_NUMBER

METHOD_FIELDS = ('inbound_payment_methods', 'outbound_payment_methods')
SEQUENCE_FIELDS = frozenset({'check_manual_sequencing', 'check_next_number'})
BANK_FIELDS = frozenset({'bank_acc_number', 'bank_name', *METHOD_FIELDS, *SEQUENCE_FIELDS})
JOURNAL_CREATE_FIELDS = frozenset({'name', 'code', 'type', 'currency', 'default_account_id', *BANK_FIELDS})
# The type is chosen at creation only: it decides the sequences, the payment methods and the accounts of the journal.
JOURNAL_PATCH_FIELDS = JOURNAL_CREATE_FIELDS - {'type'}
LIQUIDITY_TYPES = frozenset({'bank', 'cash'})


def dump_journal(journal):
    bank = journal.type == 'bank'
    show_cheques = bank and journal.env['liwan.finance.settings']._liwan_module_enabled('cheques', journal.company_id)

    def methods(direction):
        return [{'id': line.id, 'code': line.code, 'name': line.name, 'payment_account': dump_ref(line.payment_account_id)}
                for line in journal[f'{direction}_payment_method_line_ids'] if line.code != 'check_printing' or show_cheques]

    return {
        'id': journal.id,
        'name': journal.name,
        'code': journal.code,
        'type': journal.type,
        'currency': (journal.currency_id or journal.company_id.currency_id).name,
        'default_account': dump_ref(journal.default_account_id),
        'bank_acc_number': (journal.bank_acc_number or None) if bank else None,
        'bank_name': (journal.bank_id.name or None) if bank else None,
        'check_manual_sequencing': journal.check_manual_sequencing if show_cheques else None,
        'check_next_number': str(journal.check_next_number) if show_cheques else None,
        'inbound_payment_methods': methods('inbound'),
        'outbound_payment_methods': methods('outbound'),
        'active': journal.active,
    }


def dump_journals(journals):
    return [dump_journal(journal) for journal in journals]


def _parse_methods(raw, field):
    if not isinstance(raw, list):
        raise ApiError(422, 'invalid', f'{field} must be a list', field=field)
    parsed = {}
    for method in raw:
        if not isinstance(method, dict):
            raise ApiError(422, 'invalid', f'{field} must contain payment methods', field=field)
        keys = ('code', 'payment_account_id')
        reject_unknown(method, keys)
        require_keys(method, keys)
        code = parse_text(method['code'], field, required=True)
        if code in parsed:
            raise ApiError(422, 'invalid', f'{field} must not repeat a payment method', field=field)
        value = method['payment_account_id']
        parsed[code] = False if value is None else parse_id(value, field)
    return parsed


def _parse_fields(payload, journal_types):
    parsed = {}
    for field, value in payload.items():
        if field in ('name', 'code'):
            parsed[field] = parse_text(value, field, required=True)
        elif field == 'type':
            if value not in journal_types:
                raise ApiError(422, 'invalid', f'type must be one of {", ".join(sorted(journal_types))}', field='type')
            parsed[field] = value
        elif field == 'currency':
            parsed[field] = None if value is None else parse_text(value, field, required=True).upper()
        elif field in ('bank_acc_number', 'bank_name'):
            parsed[field] = None if value is None else parse_text(value, field, required=True)
            if field == 'bank_name' and len(parsed[field] or '') > 120:
                raise ApiError(422, 'invalid', 'bank name must be at most 120 characters', field=field)
        elif field == 'check_manual_sequencing':
            parsed[field] = parse_bool(value, field)
        elif field == 'check_next_number':
            if not isinstance(value, str) or not CHEQUE_NUMBER.fullmatch(value) or not 1 <= int(value) <= 2147483647:
                raise ApiError(422, 'invalid', 'invalid next cheque number', field=field)
            parsed[field] = value
        elif field in METHOD_FIELDS:
            parsed[field] = _parse_methods(value, field)
        else:
            parsed[field] = parse_id(value, field)
    return parsed


def parse_journal_create(payload, journal_types):
    reject_unknown(payload, JOURNAL_CREATE_FIELDS)
    require_keys(payload, ('name', 'code', 'type'))
    parsed = _parse_fields(payload, journal_types)
    if parsed['type'] in LIQUIDITY_TYPES and 'default_account_id' not in parsed:
        raise ApiError(422, 'invalid', 'default_account_id is required for a bank or cash journal', field='default_account_id')
    return parsed


def parse_journal_patch(payload, journal_types):
    reject_unknown(payload, JOURNAL_PATCH_FIELDS)
    require_nonempty(payload)
    return _parse_fields(payload, journal_types)
