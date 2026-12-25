# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict
from datetime import timedelta

from odoo import fields, http
from odoo.exceptions import MissingError
from odoo.http import content_disposition, request

from .common import (
    filter_domain,
    list_page,
    parse_choice,
    parse_day,
    require_any_capability,
    require_finance_module,
)
from .finance_documents import _render
from .finance_partners import company_partners_domain
from .finance_payments import (
    FinancePaymentController,
    _checked_register_wizard,
    _create_unbilled_payment,
    _find_payment,
    _find_payment_invoices,
    _immediate,
    _payment_values,
    _require_payable_invoices,
    _wizard_values,
)
from .idempotency import (
    created_response,
    delivery_id,
    find_invoice_write_source,
    idempotent,
    require_delivery_capability,
)
from .write_support import company_records, require_state
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models import approval_control as control
from odoo.addons.liwan_finance.models.account_payment_cheque import (
    CHEQUE_STATES,
    UNSETTLED_CHEQUES,
    cheque_method,
    transit_account,
    validate_check_number,
)
from odoo.addons.liwan_finance.models.posting_gate import attempt
from odoo.addons.liwan_finance.serializers.cheque import (
    dump_cheque,
    dump_cheques,
    dump_deposit,
    dump_deposits,
    parse_cheque,
    parse_deposit,
)
from odoo.addons.liwan_finance.serializers.journal import dump_journal
from odoo.addons.liwan_finance.serializers.parsing import (
    parse_text,
    reject_unknown,
    require_keys,
)
from odoo.addons.liwan_finance.serializers.payment import allocated_invoices

READ = 'finance.payments.read'
MANAGE = 'finance.payments.manage'
POST = 'finance.payments.post'
MATURITY_SOON_DAYS = 30


def _find_cheque(cheque_id):
    payment = _find_payment(cheque_id)
    if not payment.liwan_is_cheque:
        raise MissingError(request.env._('Cheque not found.'))
    require_finance_module('cheques', payment.company_id)
    return payment


def _find_deposit(deposit_id):
    deposit = request.env['account.check.deposit'].search([('id', '=', deposit_id), ('company_id', 'in', request.env.companies.ids)], limit=1)
    if not deposit:
        raise MissingError(request.env._('Cheque deposit not found.'))
    require_finance_module('cheques', deposit.company_id)
    return deposit


def _bank_journal(journal_id, company, field='journal_id'):
    return company_records('account.journal', [journal_id], field, [('company_id', '=', company.id), ('type', '=', 'bank')])


def _cheque_vals(parsed, direction, journal, *, create=False):
    values = {'liwan_is_cheque': True} if create else {}
    if 'journal_id' in parsed:
        method = cheque_method(journal, direction)
        if not transit_account(method):
            raise ApiError(422, 'cheque_account_not_reconcilable', 'configure a reconcilable cheque transit account', field='journal_id')
        values['payment_method_line_id'] = method.id
    if 'cheque_number' in parsed:
        number = parsed['cheque_number']
        if direction == 'outbound':
            if number is None:
                values['check_number'] = False
            else:
                attempt(lambda: validate_check_number(request.env, number))
                if journal.check_manual_sequencing:
                    raise ApiError(422, 'invalid', 'the journal assigns the cheque number when it posts', field='cheque_number')
                values['check_number'] = number
        else:
            if number is None:
                raise ApiError(422, 'invalid', 'enter the incoming cheque number', field='cheque_number')
            values['liwan_cheque_number'] = number
    if 'cheque_bank_name' in parsed:
        bank_name = parsed['cheque_bank_name']
        if direction == 'inbound' and bank_name is None:
            raise ApiError(422, 'invalid', 'enter the issuing bank', field='cheque_bank_name')
        values['liwan_cheque_bank_name'] = bank_name or False
    if 'maturity_date' in parsed:
        values['liwan_cheque_maturity_date'] = parsed['maturity_date'] or False
    return values


def _create_cheque(parsed):
    if 'invoice_ids' in parsed:
        invoices = find_invoice_write_source(lambda: _find_payment_invoices(parsed['invoice_ids']), MANAGE)
        _require_payable_invoices(invoices)
        if len(invoices.company_id) != 1:
            raise ApiError(422, 'invalid', 'use a single company per payment', field='invoice_ids')
        company = invoices.company_id
        require_finance_module('cheques', company)
        immediate = _immediate(company)
        journal = _bank_journal(parsed['journal_id'], company)
        direction = 'inbound' if invoices[0].is_inbound() else 'outbound'
        details = _cheque_vals(parsed, direction, journal, create=True)
        values, _journal = _wizard_values({**parsed, 'payment_method_line_id': details.pop('payment_method_line_id')}, invoices)
        # The same withholding checks as a registered payment; the cheque carries the withholding lines and is written for
        # the net amount (``account.payment._liwan_net_amount``).
        wizard = _checked_register_wizard(invoices, values)
        if wizard.payment_type != direction:
            raise ApiError(422, 'invalid', 'the cheque direction does not match these documents', field='invoice_ids')
        payment = wizard.env['liwan.finance.payment.intent']._liwan_prepare(wizard, invoices, details)
    else:
        company = request.env.company
        require_finance_module('cheques', company)
        immediate = _immediate(company)
        journal = _bank_journal(parsed['journal_id'], company)
        direction = parsed['payment_type']
        partner = company_records('res.partner', [parsed['partner_id']], 'partner_id', company_partners_domain(company))
        values = _payment_values(parsed, journal, company)
        # A cheque naming no bill is an advance: the same check as ``POST /payments/standalone``.
        payment = _create_unbilled_payment({
            **values, **_cheque_vals(parsed, direction, journal, create=True), 'partner_id': partner.id,
            'partner_type': 'customer' if direction == 'inbound' else 'supplier',
        })
    if immediate:
        payment.action_post()
    request.env['liwan.finance.audit.event']._liwan_log('payment_created', payment, outcome=payment.state)
    # The register wizard's company would close a parent journal to who reads it.
    return created_response(dump_cheque, payment.with_env(request.env))


def _guard_cheque_delivery(body, **payload):
    payment = _find_cheque(delivery_id(body))
    require_delivery_capability(payment.company_id, MANAGE)
    if body.get('state') != 'draft':
        require_delivery_capability(payment.company_id, POST)
    if 'invoice_ids' in payload:
        invoices = _find_payment_invoices(payload['invoice_ids'])
        require_delivery_capability(invoices.company_id, MANAGE)


def _guard_deposit_delivery(body, **_):
    deposit = _find_deposit(delivery_id(body))
    require_delivery_capability(deposit.company_id, MANAGE)


def _read_cheque_domain(args):
    require_finance_module('cheques')
    settings = request.env['liwan.finance.settings']
    companies = request.env.companies.filtered(lambda company: settings._liwan_module_enabled('cheques', company))
    domain = [('liwan_is_cheque', '=', True), ('company_id', 'in', companies.ids), *filter_domain(args, 'date')]
    direction = parse_choice(args.get('payment_type'), ('inbound', 'outbound'), 'payment_type')
    if direction:
        domain.append(('payment_type', '=', direction))
    if args.get('journal_id'):
        domain.append(('journal_id', '=', parse_positive_int(args['journal_id'], 'journal_id')))
    postdated = parse_choice(args.get('postdated'), ('true', 'false'), 'postdated')
    if postdated:
        domain.append(('liwan_cheque_maturity_date', '!=' if postdated == 'true' else '=', False))
    matured = parse_choice(args.get('matured'), ('true', 'false'), 'matured')
    if matured:
        today = fields.Date.context_today(request.env['account.payment'])
        domain += [('liwan_cheque_maturity_date', '!=', False), ('liwan_cheque_maturity_date', '<=' if matured == 'true' else '>', today)]
    maturity_from = parse_day(args['maturity_from'], 'maturity_from') if args.get('maturity_from') else None
    maturity_to = parse_day(args['maturity_to'], 'maturity_to') if args.get('maturity_to') else None
    if maturity_from and maturity_to and maturity_from > maturity_to:
        raise ApiError(422, 'invalid', 'maturity_to must be on or after maturity_from', field='maturity_to')
    if maturity_from:
        domain.append(('liwan_cheque_maturity_date', '>=', maturity_from))
    if maturity_to:
        domain.append(('liwan_cheque_maturity_date', '<=', maturity_to))
    query = (args.get('q') or '').strip()
    if query:
        domain += ['|', '|', '|', '|', ('liwan_cheque_number', 'ilike', query), ('check_number', 'ilike', query),
                   ('name', 'ilike', query), ('memo', 'ilike', query), ('partner_id.name', 'ilike', query)]
    return domain


def _cheque_page(cheques, limit, offset):
    return {'items': dump_cheques(cheques[offset:offset + limit]), 'total': len(cheques)}


def _setup_readiness(journals):
    sources = journals.filtered(lambda journal: not journal.bank_account_id)
    banks = journals - sources
    in_hand = {account.id for journal in sources if (account := transit_account(cheque_method(journal, 'inbound')))
               and account.account_type == 'asset_current'}
    incoming_bank = {account.id for journal in banks if (account := transit_account(cheque_method(journal, 'inbound')))}
    return {'incoming_ready': bool(in_hand), 'outgoing_ready': any(transit_account(cheque_method(journal, 'outbound')) for journal in journals),
            'deposit_ready': any(source != bank for source in in_hand for bank in incoming_bank)}


def _deposit_edit(deposit, parsed):
    values = {key: value for key, value in parsed.items() if key == 'deposit_date'}
    if 'bank_journal_id' in parsed:
        values['bank_journal_id'] = _bank_journal(parsed['bank_journal_id'], deposit.company_id, 'bank_journal_id').id
    payments = None
    if 'cheque_ids' in parsed:
        payments = company_records('account.payment', parsed['cheque_ids'], 'cheque_ids', [('company_id', '=', deposit.company_id.id), ('liwan_is_cheque', '=', True)])
    attempt(lambda: deposit._liwan_edit_batch(values, payments))


def _pdf(record, report, filename):
    lang = parse_choice(request.httprequest.args.get('lang'), ('ar', 'en'), 'lang')
    content = _render(report, record.with_context(liwan_report_lang=lang) if lang else record)
    return request.make_response(content, headers=[('Content-Type', 'application/pdf'),
                                                  ('Content-Disposition', content_disposition(filename)),
                                                  ('Cache-Control', 'private, no-store'), ('X-Content-Type-Options', 'nosniff')])


class FinanceChequeController(http.Controller):

    @http.route('/api/v1/finance/cheques', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(READ)
    def list_cheques(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        status = parse_choice(args.get('cheque_status'), CHEQUE_STATES, 'cheque_status')
        domain = _read_cheque_domain(args)
        if not status:
            return list_page('account.payment', domain, dump_cheques)
        records = request.env['account.payment'].search(domain).filtered(lambda cheque: cheque._liwan_cheque_status() == status)
        return _cheque_page(records, limit, offset)

    @http.route('/api/v1/finance/cheques/summary', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(READ)
    def cheque_summary(self, **_):
        cheques = request.env['account.payment'].search(_read_cheque_domain(request.httprequest.args))
        cheques.withholding_line_ids.mapped('amount')  # one read of the withholding lines for every cheque
        counts = dict.fromkeys(CHEQUE_STATES, 0)
        totals = {status: defaultdict(float) for status in CHEQUE_STATES}
        today = fields.Date.context_today(cheques)
        soon = today + timedelta(days=MATURITY_SOON_DAYS)
        opened = maturing = 0
        for cheque in cheques:
            status = cheque._liwan_cheque_status()
            counts[status] += 1
            # What the bank pays out; a bounced or cancelled cheque paid nothing, and its withholding is reversed with it
            # (the cheque's own ``net_amount`` is its full amount then).
            totals[status][cheque.currency_id] += cheque.amount if status in ('bounced', 'canceled') else cheque._liwan_net_amount()
            maturity = cheque.liwan_cheque_maturity_date
            if maturity and status in UNSETTLED_CHEQUES:
                opened += 1
                maturing += today <= maturity <= soon
        journals = request.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', request.env.company.id)])
        return {'statuses': {key: {'count': counts[key], 'totals': [
            {'currency': curr.name, 'amount': curr.round(amount) + 0.0}
            for curr, amount in sorted(totals[key].items(), key=lambda item: item[0].name)
        ]} for key in CHEQUE_STATES}, 'postdated_open_count': opened, 'maturing_soon_count': maturing, 'setup': _setup_readiness(journals)}

    @http.route('/api/v1/finance/cheques', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.manage')
    @idempotent(guard=_guard_cheque_delivery)
    def create_cheque(self, **payload):
        parsed = parse_cheque(payload, create=True)
        return attempt(lambda: _create_cheque(parsed))

    @http.route('/api/v1/finance/cheques/<int:cheque_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(READ)
    def get_cheque(self, cheque_id, **_):
        return dump_cheque(_find_cheque(cheque_id))

    @http.route('/api/v1/finance/cheques/<int:cheque_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(MANAGE)
    def patch_cheque(self, cheque_id, **payload):
        cheque = _find_cheque(cheque_id)
        control.lock_policies(cheque.company_id)
        control.lock(cheque)
        require_state(cheque, 'draft', 'not_draft')
        parsed = parse_cheque(payload, create=False)
        journal = _bank_journal(parsed['journal_id'], cheque.company_id) if 'journal_id' in parsed else cheque.journal_id
        values = {**_payment_values(parsed, journal, cheque.company_id), **_cheque_vals(parsed, cheque.payment_type, journal)}
        attempt(lambda: cheque.write(values))
        request.env['liwan.finance.audit.event']._liwan_log('payment_changed', cheque, fields_written=values)
        return dump_cheque(cheque)

    @http.route('/api/v1/finance/cheques/<int:cheque_id>/post', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(POST)
    def post_cheque(self, cheque_id, **payload):
        cheque = _find_cheque(cheque_id)
        reject_unknown(payload, ())
        return FinancePaymentController()._post_payment(cheque, dump_cheque)

    @http.route('/api/v1/finance/cheques/<int:cheque_id>/cancel', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def cancel_cheque(self, cheque_id, **payload):
        require_any_capability((MANAGE, POST))
        cheque = _find_cheque(cheque_id)
        require_delivery_capability(cheque.company_id, MANAGE if cheque.state == 'draft' else POST)
        reject_unknown(payload, ())
        return FinancePaymentController()._cancel_payment(cheque, dump_cheque)

    @http.route('/api/v1/finance/cheques/<int:cheque_id>/reset-to-draft', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def reset_cheque(self, cheque_id, **payload):
        require_any_capability((MANAGE, POST))
        cheque = _find_cheque(cheque_id)
        require_delivery_capability(cheque.company_id, POST if cheque.move_id else MANAGE)
        reject_unknown(payload, ())
        return FinancePaymentController()._reset_payment(cheque, dump_cheque)

    @http.route('/api/v1/finance/cheques/<int:cheque_id>/bounce', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(POST)
    def bounce_cheque(self, cheque_id, **payload):
        cheque = _find_cheque(cheque_id)
        reject_unknown(payload, ('bounce_date', 'reason'))
        require_keys(payload, ('bounce_date', 'reason'))
        day = parse_day(payload['bounce_date'], 'bounce_date')
        reason = parse_text(payload['reason'], 'reason', required=True)
        attempt(allocated_invoices(cheque)._liwan_require_open_journal)
        attempt(lambda: cheque._liwan_bounce_cheque(day, reason))
        return dump_cheque(cheque)

    @http.route('/api/v1/finance/cheques/<int:cheque_id>/mark-printed', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(MANAGE)
    def mark_cheque_printed(self, cheque_id, **payload):
        cheque = _find_cheque(cheque_id)
        reject_unknown(payload, ('check_number',))
        if 'check_number' in payload:
            attempt(lambda: validate_check_number(request.env, payload['check_number'], 'check_number'))
        attempt(lambda: cheque._liwan_mark_cheque_printed(payload.get('check_number')))
        return dump_cheque(cheque)

    @http.route('/api/v1/finance/cheques/<int:cheque_id>/pdf', type='http', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(READ)
    def cheque_pdf(self, cheque_id, **_):
        cheque = _find_cheque(cheque_id)
        attempt(lambda: cheque._liwan_check_printable('pdf'))
        if not cheque.check_number:
            raise ApiError(422, 'cheque_number_missing', 'enter the pre-printed cheque number', field='check_number')
        return _pdf(cheque, 'liwan_finance.action_report_cheque_voucher', f'cheque-{cheque.check_number}.pdf')

    @http.route('/api/v1/finance/cheques/deposits', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(READ)
    def list_cheque_deposits(self, **_):
        require_finance_module('cheques')
        args = request.httprequest.args
        settings = request.env['liwan.finance.settings']
        companies = request.env.companies.filtered(lambda company: settings._liwan_module_enabled('cheques', company))
        domain = [('company_id', 'in', companies.ids), *filter_domain({key: args.get(key) for key in ('date_from', 'date_to')}, 'deposit_date')]
        state = parse_choice(args.get('state'), ('draft', 'done'), 'state')
        if state:
            domain.append(('state', '=', state))
        for key in ('journal_id', 'bank_journal_id'):
            if args.get(key):
                domain.append((key, '=', parse_positive_int(args[key], key)))
        if query := (args.get('q') or '').strip():
            domain.append(('name', 'ilike', query))
        return list_page('account.check.deposit', domain, dump_deposits)

    @http.route('/api/v1/finance/cheques/deposits/eligible', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(READ)
    def eligible_cheques(self, **_):
        args = request.httprequest.args
        require_keys(args, ('journal_id', 'deposit_date'))
        journal_id = parse_positive_int(args['journal_id'], 'journal_id')
        journal = request.env['account.journal'].search([('id', '=', journal_id), ('type', '=', 'bank'),
                                                         ('company_id', 'in', request.env.companies.ids), ('bank_account_id', '=', False)], limit=1)
        if not journal:
            raise MissingError(request.env._('Check journal not found.'))
        require_finance_module('cheques', journal.company_id)
        day = parse_day(args['deposit_date'], 'deposit_date')
        cheques = request.env['account.check.deposit']._liwan_eligible_cheques(journal, day)
        return _cheque_page(cheques, *parse_page(args))

    @http.route('/api/v1/finance/cheques/deposits', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.manage')
    @idempotent(guard=_guard_deposit_delivery)
    def create_cheque_deposit(self, **payload):
        company = request.env.company
        require_finance_module('cheques', company)
        parsed = parse_deposit(payload, create=True)
        journal = _bank_journal(parsed['journal_id'], company)
        bank = _bank_journal(parsed['bank_journal_id'], company, 'bank_journal_id')
        deposit = attempt(lambda: request.env['account.check.deposit'].create({
            'journal_id': journal.id, 'bank_journal_id': bank.id, 'company_id': company.id, 'deposit_date': parsed['deposit_date'],
        }))
        if 'cheque_ids' in parsed:
            _deposit_edit(deposit, {'cheque_ids': parsed['cheque_ids']})
        return created_response(dump_deposit, deposit)

    @http.route('/api/v1/finance/cheques/deposits/<int:deposit_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(READ)
    def get_cheque_deposit(self, deposit_id, **_):
        return dump_deposit(_find_deposit(deposit_id))

    @http.route('/api/v1/finance/cheques/deposits/<int:deposit_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(MANAGE)
    def patch_cheque_deposit(self, deposit_id, **payload):
        deposit = _find_deposit(deposit_id)
        _deposit_edit(deposit, parse_deposit(payload, create=False))
        return dump_deposit(deposit)

    @http.route('/api/v1/finance/cheques/deposits/<int:deposit_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(MANAGE)
    def delete_cheque_deposit(self, deposit_id, **payload):
        deposit = _find_deposit(deposit_id)
        reject_unknown(payload, ())
        attempt(deposit.unlink)
        return request.make_json_response('', status=204)

    @http.route('/api/v1/finance/cheques/deposits/<int:deposit_id>/validate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(POST)
    def validate_cheque_deposit(self, deposit_id, **payload):
        deposit = _find_deposit(deposit_id)
        reject_unknown(payload, ())
        attempt(deposit.validate_deposit)
        return dump_deposit(deposit)

    @http.route('/api/v1/finance/cheques/deposits/<int:deposit_id>/reset-to-draft', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability(POST)
    def reset_cheque_deposit(self, deposit_id, **payload):
        deposit = _find_deposit(deposit_id)
        reject_unknown(payload, ())
        attempt(deposit.backtodraft)
        return dump_deposit(deposit)

    @http.route('/api/v1/finance/cheques/deposits/<int:deposit_id>/pdf', type='http', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability(READ)
    def cheque_deposit_pdf(self, deposit_id, **_):
        return _pdf(_find_deposit(deposit_id), 'account_check_deposit.report_account_check_deposit', f'cheque-deposit-{deposit_id}.pdf')

    @http.route('/api/v1/finance/cheques/setup-journal', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.journals.manage', 'finance.accounts.manage')
    def setup_cheque_journal(self, **payload):
        require_finance_module('cheques')
        reject_unknown(payload, ())
        journal = attempt(request.env['account.journal']._liwan_setup_cheque_journal)
        return request.make_json_response(dump_journal(journal), status=201)
