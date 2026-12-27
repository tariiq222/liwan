# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from .common import list_page, parse_choice, require_capability, require_finance_module
from .write_support import company_records, currency_id_of, require_active_accounts
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method
from odoo.addons.liwan_finance.models.posting_gate import attempt
from odoo.addons.liwan_finance.models.sale_codes import CODE_SIZE
from odoo.addons.liwan_finance.serializers.journal import (
    BANK_FIELDS,
    METHOD_FIELDS,
    SEQUENCE_FIELDS,
    dump_journal,
    dump_journals,
    parse_journal_create,
    parse_journal_patch,
)


def _journal_types():
    return request.env['account.journal']._fields['type'].get_values(request.env)


def _find_journal(journal_id):
    journal = request.env['account.journal'].with_context(active_test=False).search(
        [('id', '=', journal_id), ('company_id', 'in', request.env.companies.ids)], limit=1,
    )
    if not journal:
        raise MissingError(request.env._('account.journal %(id)s does not exist', id=journal_id))
    return journal


def _require_free_code(code, company, journal=None):
    """Odoo enforces the code with a SQL constraint, which would abort the request transaction: check it up front. The model
    itself checks the code of a sales journal, over the whole establishment."""
    taken = request.env['account.journal'].with_context(active_test=False).search_count([
        ('company_id', '=', company.id), ('code', '=', code), ('id', '!=', journal.id if journal else 0),
    ], limit=1)
    if taken:
        raise ApiError(422, 'invalid', 'code is already used by another journal', field='code')


def _save(action, journal, code=None):
    """Run ``action``, which gives ``journal`` (empty for a new one) the sales ``code``, if any. A code that another request took
    after the check reaches the unique index and is answered as any taken code: the code as stock stores it counts as taken,
    since this transaction may not see the journal that has it."""
    try:
        with request.env.cr.savepoint():
            return attempt(action)
    except UniqueViolation as error:
        if code and error.diag.table_name == journal._table:
            company = journal.company_id or request.env.company
            attempt(lambda: journal._liwan_require_free_sale_code(company, code, taken=[code[:CODE_SIZE]]))
        raise


def _values(parsed, company):
    values = {key: parsed[key] for key in ('name', 'code', 'type') if key in parsed}
    if 'currency' in parsed:
        request.env['liwan.finance.settings']._liwan_require_currency(parsed['currency'], company)
        values['currency_id'] = currency_id_of(parsed['currency'])
    if 'default_account_id' in parsed:
        values['default_account_id'] = company_records(
            'account.account', [parsed['default_account_id']], 'default_account_id',
            request.env['account.account']._check_company_domain(company),
        ).id
    return values


# The accounts stock offers a payment method line (account/models/account_payment_method.py), enforced there in the view only.
METHOD_ACCOUNT_TYPES = ('asset_current', 'liability_current')


def _require_method_account(journal, account_id, field):
    """Refuse an account stock would not offer on a payment method of ``journal``: another company's, an archived one,
    a type other than current assets or liabilities (the journal's own default account excepted) or, for any other
    account, one that does not allow reconciliation."""
    default = journal.default_account_id
    account = company_records('account.account', [account_id], field, [
        *request.env['account.account']._check_company_domain(journal.company_id), ('active', '=', True),
        '|', ('account_type', 'in', METHOD_ACCOUNT_TYPES), ('id', '=', default.id or 0),
    ])
    if account != default and not account.reconcile:
        raise ApiError(422, 'invalid', 'the payment method account must allow reconciliation', field=field)


def _require_no_cheque_dependents(journal, field=None, direction=None):
    if journal._liwan_has_cheque_dependents(direction):
        raise ApiError(
            422, 'cheques_unsettled',
            'settle the open cheques and draft deposits of this journal before changing it', field=field,
        )


def _changes_cheque_method(journal, direction, lines, account_id):
    return lines == cheque_method(journal, direction) and lines.payment_account_id.id != (account_id or False)


def _apply_bank_fields(journal, parsed):
    if not BANK_FIELDS.intersection(parsed):
        return
    if journal.type != 'bank':
        raise ApiError(422, 'invalid', 'cheque and bank configuration requires a bank journal', field='type')
    if SEQUENCE_FIELDS.intersection(parsed) or 'check_printing' in parsed.get('outbound_payment_methods', {}):
        require_finance_module('cheques', journal.company_id)
    if not journal.bank_account_id and parsed.get('bank_acc_number'):
        _require_no_cheque_dependents(journal, 'bank_acc_number', 'inbound')
    sequence = {key: parsed[key] for key in SEQUENCE_FIELDS if key in parsed}
    if sequence:
        journal.write(sequence)
    if {'bank_acc_number', 'bank_name'}.intersection(parsed):
        number = parsed.get('bank_acc_number', journal.bank_acc_number)
        name = parsed.get('bank_name', journal.bank_id.name)
        if not number:
            if name and 'bank_name' in parsed:
                raise ApiError(422, 'invalid', 'enter a bank account number before assigning a bank', field='bank_acc_number')
            journal.bank_account_id = False
        else:
            bank = request.env['res.bank'].search([('name', '=ilike', name)], limit=1) if name else request.env['res.bank']
            if name and not bank:
                bank = request.env['res.bank'].create({'name': name})
            if number != journal.bank_acc_number:
                journal.set_bank_account(number, bank.id)
                if not journal.bank_account_id:
                    raise ApiError(
                        422, 'invalid',
                        'bank account number could not be linked to this journal',
                        field='bank_acc_number',
                    )
            if 'bank_name' in parsed:
                journal.bank_account_id.bank_id = bank
    for direction, field in zip(('inbound', 'outbound'), METHOD_FIELDS):
        for code, account_id in parsed.get(field, {}).items():
            lines = journal[f'{direction}_payment_method_line_ids'].filtered(lambda line: line.code == code)
            if len(lines) != 1:
                raise ApiError(422, 'invalid', 'payment method is not unique on this journal', field=field)
            if account_id:
                _require_method_account(journal, account_id, field)
            if _changes_cheque_method(journal, direction, lines, account_id):
                _require_no_cheque_dependents(journal, field, direction)
            lines.payment_account_id = account_id


class FinanceJournalController(http.Controller):

    @http.route('/api/v1/finance/journals', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_journals(self, **_):
        require_capability('finance.journals.read')
        args = request.httprequest.args
        archived = parse_choice(args.get('archived'), {'true', 'false'}, 'archived') == 'true'
        domain = [('company_id', 'in', request.env.companies.ids), ('active', '=', not archived)]
        journal_type = parse_choice(args.get('type'), _journal_types(), 'type')
        if journal_type:
            domain.append(('type', '=', journal_type))
        return list_page('account.journal', domain, dump_journals)

    @http.route('/api/v1/finance/journals/<int:journal_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_journal(self, journal_id):
        require_capability('finance.journals.read')
        return dump_journal(_find_journal(journal_id))

    @http.route('/api/v1/finance/journals', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def create_journal(self, **payload):
        require_capability('finance.journals.manage')
        parsed = parse_journal_create(payload, _journal_types())
        values = _values(parsed, request.env.company)
        company, journals = request.env.company, request.env['account.journal']
        sale = values['type'] == 'sale'
        if not sale:
            _require_free_code(values['code'], company)
        journal = _save(lambda: journals.create({**values, 'company_id': company.id}), journals, values['code'] if sale else None)
        attempt(lambda: _apply_bank_fields(journal, parsed))
        request.env['liwan.finance.audit.event']._liwan_log('journal_created', journal, fields_written=parsed)
        return request.make_json_response(dump_journal(journal), status=201)

    @http.route('/api/v1/finance/journals/<int:journal_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_journal(self, journal_id, **payload):
        require_capability('finance.journals.manage')
        journal = _find_journal(journal_id)
        parsed = parse_journal_patch(payload, _journal_types())
        values = _values(parsed, journal.company_id)
        sale = journal.type == 'sale'
        if 'code' in values and not sale:
            _require_free_code(values['code'], journal.company_id, journal)
        company_currency = journal.company_id.currency_id
        if 'currency' in parsed and (journal.currency_id or company_currency).name != (parsed['currency'] or company_currency.name):
            _require_no_cheque_dependents(journal, 'currency')
        if values:
            _save(lambda: journal.write(values), journal, values.get('code') if sale else None)
        attempt(lambda: _apply_bank_fields(journal, parsed))
        request.env['liwan.finance.audit.event']._liwan_log('journal_changed', journal, fields_written=parsed)
        return dump_journal(journal)

    @http.route('/api/v1/finance/journals/<int:journal_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def archive_journal(self, journal_id, **_):
        require_capability('finance.journals.manage')
        journal = _find_journal(journal_id)
        # Stock refuses with an English walkthrough of Odoo's own menus, which LiwanOS does not have.
        drafts = request.env['account.move'].search_count([('journal_id', '=', journal.id), ('state', '=', 'draft')])
        if drafts:
            raise ApiError(422, 'journal_has_drafts', 'the journal still has draft entries: post or delete them first', details={'count': drafts})
        _require_no_cheque_dependents(journal)
        attempt(journal.action_archive)
        request.env['liwan.finance.audit.event']._liwan_log('journal_archived', journal)
        return dump_journal(journal)

    @http.route('/api/v1/finance/journals/<int:journal_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def unarchive_journal(self, journal_id, **_):
        require_capability('finance.journals.manage')
        journal = _find_journal(journal_id)
        # Unarchiving puts the journal's currency back in use: a foreign one needs the multi-currency section.
        request.env['liwan.finance.settings']._liwan_require_currency(journal.currency_id.name or None, journal.company_id)
        require_active_accounts(journal, journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids)
        attempt(journal.action_unarchive)
        request.env['liwan.finance.audit.event']._liwan_log('journal_unarchived', journal)
        return dump_journal(journal)
