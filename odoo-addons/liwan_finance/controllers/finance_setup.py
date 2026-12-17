# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, http
from odoo.http import request

from .common import parse_day, require_capability
from .write_support import company_records
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    require_expected_context,
    requires_feature,
)
from odoo.addons.liwan_finance.models.finance_settings import SETUP_MANAGE, SETUP_READ
from odoo.addons.liwan_finance.models.setup_service import EXCHANGE_FIELDS
from odoo.addons.liwan_finance.serializers.setup import dump_setup

# The soft locks move both ways. The hard lock date is irreversible in stock Odoo, so only its own route writes it.
LOCK_DATE_FIELDS = ('fiscalyear_lock_date', 'tax_lock_date', 'sale_lock_date', 'purchase_lock_date')
FISCAL_DAYS = range(1, 32)
FISCAL_MONTHS = range(1, 13)


def _require_payload(payload, allowed):
    unknown = sorted(set(payload) - set(allowed))
    if unknown:
        raise ApiError(422, 'invalid', f'unknown field: {unknown[0]}', field=unknown[0])
    if not payload:
        raise ApiError(422, 'invalid', 'no fields to update')


def _parse_int_in(value, field, allowed):
    if isinstance(value, bool) or not isinstance(value, int) or value not in allowed:
        raise ApiError(422, 'invalid', f'{field} must be an integer from {allowed[0]} to {allowed[-1]}', field=field)
    return value


def _parse_lock_date(value, field):
    if value is None:
        return False
    if not isinstance(value, str):
        raise ApiError(422, 'invalid', f'{field} must be an ISO date (YYYY-MM-DD) or null', field=field)
    return parse_day(value, field)


def _transfer_account(value, company):
    """The reconcilable current-asset account that internal transfers pass through."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ApiError(422, 'invalid', 'transfer_account_id must be an account id', field='transfer_account_id')
    return company_records(
        'account.account', [value], 'transfer_account_id',
        [*request.env['account.account']._check_company_domain(company), ('reconcile', '=', True), ('account_type', '=', 'asset_current')],
    )


def _exchange_reference(company, field, value):
    if value is None:
        return False
    if type(value) is not int or value <= 0:
        raise ApiError(422, 'invalid', 'Expected an id or null', field=field)
    if field == 'currency_exchange_journal_id':
        domain = [('company_id', '=', company.id), ('type', '=', 'general')]
        return company_records('account.journal', [value], field, domain).id
    kind = ('internal_group', '=', 'income') if field == 'income_currency_exchange_account_id' else ('account_type', 'in', ('expense', 'expense_other'))
    domain = [*request.env['account.account']._check_company_domain(company), kind]
    return company_records('account.account', [value], field, domain).id


def parse_fiscal_vals(payload, company):
    _require_payload(payload, ('fiscalyear_last_day', 'fiscalyear_last_month', 'transfer_account_id', *LOCK_DATE_FIELDS, *EXCHANGE_FIELDS))
    vals = {}
    for field, value in payload.items():
        if field == 'fiscalyear_last_day':
            vals[field] = _parse_int_in(value, field, FISCAL_DAYS)
        elif field == 'fiscalyear_last_month':
            vals[field] = str(_parse_int_in(value, field, FISCAL_MONTHS))
        elif field == 'transfer_account_id':
            vals[field] = _transfer_account(value, company).id
        elif field in EXCHANGE_FIELDS:
            vals[field] = _exchange_reference(company, field, value)
        else:
            vals[field] = _parse_lock_date(value, field)

    fiscal_fields = ('fiscalyear_last_day', 'fiscalyear_last_month')
    fiscal_year_changes = any(
        field in vals and vals[field] != company[field]
        for field in fiscal_fields
    )
    if fiscal_year_changes and request.env['account.move'].search_count([
        ('company_id', '=', company.id), ('state', '=', 'posted'),
    ]):
        # Corrections after posted entries require an operator maintenance window, not an API path.
        raise ApiError(
            422, 'fiscal_year_has_posted_entries',
            'the fiscal year end cannot be changed after journal entries have been posted',
        )
    if vals.get('fiscalyear_lock_date'):
        _require_fx_ready(company, 'fiscalyear_lock_date', vals['fiscalyear_lock_date'])
    _require_no_unreconciled_lines(vals, company)
    _require_no_unposted_depreciation(vals, company)
    return vals


def _require_fx_ready(company, field, day):
    for code, message, details in request.env['liwan.finance.fx.revaluation']._liwan_lock_blockers(company, day):
        raise ApiError(422, code, message, field=field, details=details)


def _lock_of(vals):
    """``(field, date)`` of the fiscal or hard lock ``vals`` writes."""
    field = 'hard_lock_date' if vals.get('hard_lock_date') else 'fiscalyear_lock_date'
    return field, vals.get(field)


def _require_no_unposted_depreciation(vals, company):
    """A fiscal or hard lock needs the depreciation due up to it posted, and in refuse mode no draft ordinary assets
    starting up to it: their entries would be refused for good."""
    field, lock = _lock_of(vals)
    if not lock:
        return
    count = request.env['account.asset.line']._liwan_unposted_depreciation_count(company, lock)
    if count:
        raise ApiError(
            422, 'unposted_depreciation', 'depreciation due up to the lock date must be posted first',
            field=field, details={'count': count},
        )
    drafts = request.env['account.asset']._liwan_locked_draft_count(company, lock)
    if drafts:
        raise ApiError(
            422, 'draft_assets_in_period', 'draft assets starting up to the lock date must be validated or deleted first',
            field=field, details={'count': drafts},
        )


def _require_no_unreconciled_lines(vals, company):
    """A fiscal or hard lock needs every bank statement line up to it reconciled; stock refuses with an English sentence, this names the count."""
    field, lock = _lock_of(vals)
    if not lock:
        return
    count = request.env['account.bank.statement.line'].search_count([
        ('company_id', 'child_of', company.ids), ('is_reconciled', '=', False), ('date', '<=', lock),
        ('move_id.state', 'in', ('draft', 'posted')),
    ])
    if count:
        raise ApiError(
            422, 'unreconciled_bank_lines', 'bank statement lines up to the lock date are not reconciled',
            field=field, details={'count': count},
        )


def parse_hard_lock_vals(payload, company):
    """The one irreversible write: a dated hard lock, stated with an explicit confirmation, that only moves later.

    Returns no values when that date is already in force."""
    _require_payload(payload, ('hard_lock_date', 'confirm'))
    if payload.get('confirm') is not True:
        raise ApiError(422, 'invalid', 'the irreversible hard lock must be confirmed with confirm: true', field='confirm')
    value = payload.get('hard_lock_date')
    if not isinstance(value, str):
        raise ApiError(422, 'invalid', 'hard_lock_date must be an ISO date (YYYY-MM-DD)', field='hard_lock_date')
    lock = parse_day(value, 'hard_lock_date')
    if lock > fields.Date.context_today(request.env.user):
        raise ApiError(422, 'invalid', 'the hard lock date cannot be in the future', field='hard_lock_date')
    if company.hard_lock_date and lock < company.hard_lock_date:
        raise ApiError(
            422, 'lock_date_loosening', 'the hard lock date is irreversible and can only move later', field='hard_lock_date',
        )
    if company.hard_lock_date == lock:
        # Already in force: nothing to write and nothing to audit.
        return {}
    _require_fx_ready(company, 'hard_lock_date', lock)
    drafts = request.env['account.move'].search_count([
        ('company_id', 'child_of', company.ids), ('state', '=', 'draft'), ('date', '<=', lock),
    ])
    if drafts:
        raise ApiError(
            422, 'draft_entries_in_period', 'draft entries up to the hard lock date must be posted or deleted first',
            field='hard_lock_date', details={'count': drafts},
        )
    vals = {'hard_lock_date': lock}
    _require_no_unreconciled_lines(vals, company)
    _require_no_unposted_depreciation(vals, company)
    return vals


def _require_setup_capability(capability):
    """Refuse unless ``capability`` is held in the current company itself; return that company.

    The route gate also admits a grant held in a descendant branch, but every setup route reads or writes
    one company's fiscal settings, so the grant must be held in that same company."""
    company = request.env.company
    if not request.env['liwan.access.service']._liwan_has_capability(request.env.user, capability, company=company):
        raise ApiError(403, 'forbidden', f'{capability} is required in the company it acts on')
    return company


class FinanceSetupController(http.Controller):

    @http.route('/api/v1/finance/setup', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_setup(self, **_):
        require_capability(SETUP_READ)
        return dump_setup(_require_setup_capability(SETUP_READ))

    @http.route('/api/v1/finance/setup/fiscal', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_fiscal(self, **payload):
        require_capability(SETUP_MANAGE)
        # Read the identity once: the company capability, the precondition, the parsed payload and the
        # write that follows all act on this same company, so a company switch cannot move the target.
        company = _require_setup_capability(SETUP_MANAGE)
        require_expected_context(request.env.user, company)
        request.env['liwan.finance.setup']._liwan_write_company(company, parse_fiscal_vals(payload, company))
        return dump_setup(company)

    @http.route('/api/v1/finance/setup/fiscal/lock', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def lock_fiscal(self, **payload):
        require_capability(SETUP_MANAGE)
        company = _require_setup_capability(SETUP_MANAGE)
        require_expected_context(request.env.user, company)
        vals = parse_hard_lock_vals(payload, company)
        if vals:
            request.env['liwan.finance.setup']._liwan_write_company(company, vals)
        return dump_setup(company)
