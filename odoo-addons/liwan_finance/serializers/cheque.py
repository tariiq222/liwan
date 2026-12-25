# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .common import UNSET, dump_day, dump_ref
from .parsing import (
    parse_day,
    parse_id,
    parse_id_list,
    parse_text,
    reject_unknown,
    require_keys,
    require_nonempty,
)
from .payment import (
    allocated_invoices,
    dump_payment,
    parse_payment_patch,
    parse_payment_register,
    parse_payment_standalone,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.account_payment_cheque import LIVE_PAYMENT_STATES
from odoo.addons.liwan_finance.models.posting_gate import (
    PARENT_JOURNAL,
    is_period_locked,
)

CHEQUE_INPUTS = ('cheque_number', 'cheque_bank_name', 'maturity_date')


def _cheque_fields(payload, *, create):
    details = {}
    for field, size in (('cheque_number', 32), ('cheque_bank_name', 120)):
        if field in payload:
            if not create and payload[field] is None:
                details[field] = None
            else:
                details[field] = parse_text(payload[field], field, required=True)
                if len(details[field]) > size:
                    raise ApiError(422, 'invalid', f'{field} must be at most {size} characters', field=field)
    if 'maturity_date' in payload:
        details['maturity_date'] = None if payload['maturity_date'] is None else parse_day(payload['maturity_date'], 'maturity_date')
    return details


def parse_cheque(payload, *, create):
    normal = {key: value for key, value in payload.items() if key not in CHEQUE_INPUTS}
    reject_unknown(normal, {'amount', 'payment_date', 'journal_id', 'memo'} | ({'invoice_ids', 'payment_type', 'partner_id'} if create else set()))
    details = _cheque_fields(payload, create=create)
    if create and 'invoice_ids' in normal:
        values = parse_payment_register(normal)
    elif create:
        values = parse_payment_standalone(normal)
    else:
        require_nonempty(payload)
        values = parse_payment_patch(normal) if normal else {}
    return {**values, **details}


def parse_deposit(payload, *, create):
    keys = ('deposit_date', 'bank_journal_id', 'journal_id') if create else ('deposit_date', 'bank_journal_id')
    reject_unknown(payload, {*keys, 'cheque_ids'})
    if create:
        require_keys(payload, keys)
    else:
        require_nonempty(payload)
    parsers = {'deposit_date': parse_day, 'cheque_ids': parse_id_list}
    return {key: parsers.get(key, parse_id)(value, key) for key, value in payload.items()}


def _deposit_ref(deposit):
    return {'id': deposit.id, 'name': deposit.name, 'state': deposit.state, 'deposit_date': dump_day(deposit.deposit_date)}


def dump_cheque(payment, write_block=UNSET, *, detail=True):
    row = dump_payment(payment, write_block, detail=detail)
    row.update(cheque_status=payment._liwan_cheque_status(), cheque_number=payment._liwan_cheque_number() or None,
               cheque_bank_name=payment._liwan_cheque_bank() or None, maturity_date=dump_day(payment.liwan_cheque_maturity_date))
    service = payment.env['liwan.finance.actions']
    offers = []
    if payment.state in LIVE_PAYMENT_STATES:
        closed = PARENT_JOURNAL if allocated_invoices(payment)._liwan_closed_documents() else None
        offers.append(('bounce', 'finance.payments.post', payment._liwan_cheque_action_block('bounce') or closed))
        if payment.payment_type == 'outbound':
            blocked = payment._liwan_cheque_action_block('pdf')
            if not payment.is_sent:
                offers.append(('mark_printed', 'finance.payments.manage', blocked))
            access = payment.env['liwan.access.service']
            if access._liwan_has_capability(payment.env.user, 'finance.payments.read', company=payment.company_id):
                reason = blocked or (None if payment.check_number else 'cheque_number_missing')
                if reason:
                    row['blocked_actions'].append({'action': 'pdf', 'reason': reason})
                else:
                    row['allowed_actions'].append('pdf')
    block = service._liwan_write_block() if write_block is UNSET else write_block
    for key, values in service._liwan_resolve(payment.company_id, offers, block).items():
        row[key].extend(values)
    if detail:
        deposit = payment._liwan_cheque_deposit()
        row.pop('paired_payment')
        row.update(amount_in_words=payment.check_amount_in_words or '', is_sent=payment.is_sent,
                   deposit=_deposit_ref(deposit) if deposit else None, bounced_move=dump_ref(payment.liwan_cheque_bounced_move_id),
                   bounce_date=dump_day(payment.liwan_cheque_bounce_date), bounce_reason=payment.liwan_cheque_bounce_reason or None)
    return row


def dump_cheques(payments):
    block = payments.env['liwan.finance.actions']._liwan_write_block()
    return [dump_cheque(payment, block, detail=False) for payment in payments]


def dump_deposit(deposit, *, detail=True):
    row = {**_deposit_ref(deposit), 'journal': dump_ref(deposit.journal_id), 'bank_journal': dump_ref(deposit.bank_journal_id),
           'currency': deposit.currency_id.name, 'total_amount': deposit.currency_id.round(deposit.total_amount) + 0.0,
           'check_count': deposit.check_count, 'cleared': deposit._liwan_cleared()}
    if detail:
        service = deposit.env['liwan.finance.actions']
        locked = 'period_locked' if is_period_locked(deposit.deposit_date, deposit.journal_id, company=deposit.company_id) else None
        offers = [('edit', 'finance.payments.manage', None), ('delete', 'finance.payments.manage', None),
                  ('validate', 'finance.payments.post', locked or (None if deposit.check_count else 'empty_deposit'))] if deposit.state == 'draft' else [
                      ('reset_to_draft', 'finance.payments.post', deposit._liwan_reset_block() or locked)]
        actions = service._liwan_resolve(deposit.company_id, offers, service._liwan_write_block())
        if deposit.env['liwan.access.service']._liwan_has_capability(deposit.env.user, 'finance.payments.read', company=deposit.company_id):
            actions['allowed_actions'].append('pdf')
        row.update(cheques=dump_cheques(deposit.check_payment_ids.move_id.origin_payment_id), move=dump_ref(deposit.move_id), **actions)
    return row


def dump_deposits(deposits):
    return [dump_deposit(deposit, detail=False) for deposit in deposits]
