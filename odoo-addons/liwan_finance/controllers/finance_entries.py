# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, http
from odoo.exceptions import MissingError
from odoo.http import request

from .analytic_support import distribution_values, require_plain_distributions
from .common import (
    filter_domain,
    list_page,
    parse_choice,
    require_capability,
    require_finance_module,
    schedule_domain,
    state_summary,
)
from .finance_partners import company_partners_domain
from .idempotency import idempotent
from .write_support import company_records, require_state
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models.posting_gate import (
    attempt,
    require_balanced,
    require_open_period,
)
from odoo.addons.liwan_finance.serializers.entry import (
    dump_entries,
    dump_entry_detail,
    parse_entry_create,
    parse_entry_patch,
)
from odoo.addons.liwan_finance.serializers.parsing import require_nonempty


def manual_entries_domain():
    """The company's manual journal entries.

    Entries that Odoo generates stay out: the journal entry of a payment or bank statement line (and
    its reversals), the cash-basis tax entries and the exchange-difference entries. Invoices are not
    ``entry`` moves at all.
    """
    return [
        ('company_id', 'in', request.env.companies.ids),
        ('move_type', '=', 'entry'),
        ('origin_payment_id', '=', False),
        ('liwan_check_deposit_id', '=', False),
        ('liwan_bounced_payment_id', '=', False),
        ('statement_line_id', '=', False),
        ('tax_cash_basis_origin_move_id', '=', False),
        ('tax_cash_basis_rec_id', '=', False),
        ('exchange_diff_partial_ids', '=', False),
        '|', ('reversed_entry_id', '=', False),
        '&', ('reversed_entry_id.origin_payment_id', '=', False), ('reversed_entry_id.statement_line_id', '=', False),
    ]


def _find_entry(entry_id):
    entry = request.env['account.move'].search([('id', '=', entry_id), *manual_entries_domain()], limit=1)
    if not entry:
        raise MissingError(request.env._('account.move %(id)s does not exist', id=entry_id))
    if entry.liwan_fx_role and request.httprequest.method not in ('GET', 'HEAD'):
        raise ApiError(422, 'fx_revaluation_managed', 'Manage this entry through its currency revaluation.')
    return entry


def _find_readable_entry(entry_id):
    cheque_entry = request.env['account.move'].search([
        ('id', '=', entry_id), ('company_id', 'in', request.env.companies.ids), ('move_type', '=', 'entry'),
        '|', ('liwan_check_deposit_id', '!=', False), ('liwan_bounced_payment_id', '!=', False),
    ], limit=1)
    if cheque_entry:
        require_finance_module('cheques', cheque_entry.company_id)
        return cheque_entry
    return _find_entry(entry_id)


def line_references(line, index, company, stored):
    values = {}
    values['account_id'] = company_records(
        'account.account', [line['account_id']], f'lines[{index}].account_id',
        request.env['account.account']._check_company_domain(company),
    ).id
    if 'partner_id' in line:
        values['partner_id'] = company_records(
            'res.partner', [line['partner_id']], f'lines[{index}].partner_id', company_partners_domain(company),
        ).id
    if 'analytic_distribution' in line:
        values['analytic_distribution'] = distribution_values(
            line['analytic_distribution'], f'lines[{index}].analytic_distribution', company=company, stored=stored,
        )
    return values


def _line_command(line, index, company, stored):
    values = {key: line[key] for key in ('name', 'debit', 'credit')}
    return Command.create({**values, **line_references(line, index, company, stored)})


def _entry_values(parsed, company, stored=()):
    """ORM values for the parsed keys of a create/patch body; related records are checked in the company.

    ``stored`` are the analytic distributions the entry's lines already hold (see ``distribution_values``)."""
    values = {key: parsed[key] for key in ('date',) if key in parsed}
    if 'ref' in parsed:
        values['ref'] = parsed['ref'] or False
    if 'journal_id' in parsed:
        values['journal_id'] = company_records(
            'account.journal', [parsed['journal_id']], 'journal_id',
            [*request.env['account.journal']._check_company_domain(company), ('type', '=', 'general')],
        ).id
    if 'lines' in parsed:
        require_balanced(parsed['lines'], company=company)
        # A body that carries lines replaces every existing line of the entry.
        values['line_ids'] = [
            Command.clear(),
            *(_line_command(line, index, company, stored) for index, line in enumerate(parsed['lines'])),
        ]
    return values


def _reconciled_lines(entry):
    return entry.line_ids.filtered(lambda line: line.matched_debit_ids or line.matched_credit_ids)


def _require_no_reconciliations(entry):
    """A posted entry whose lines are reconciled cannot be reset: POST .../unreconcile first."""
    lines = _reconciled_lines(entry)
    if lines:
        raise ApiError(
            422, 'has_reconciliations', 'the entry has reconciled lines: POST /entries/<id>/unreconcile first',
            details={'line_ids': lines.ids},
        )


def _entries_domain(args, *, include_state=True):
    domain = manual_entries_domain() + filter_domain(args, 'date') + schedule_domain(args)
    state = parse_choice(args.get('state'), request.env['account.move']._fields['state'].get_values(request.env), 'state')
    if state and include_state:
        domain.append(('state', '=', state))
    if args.get('journal_id'):
        domain.append(('journal_id', '=', parse_positive_int(args['journal_id'], 'journal_id')))
    query = (args.get('q') or '').strip()
    if query:
        domain += ['|', ('name', 'ilike', query), ('ref', 'ilike', query)]
    return domain


class FinanceEntryController(http.Controller):

    @http.route('/api/v1/finance/entries', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_entries(self, **_):
        require_capability('finance.entries.read')
        return list_page('account.move', _entries_domain(request.httprequest.args), dump_entries)

    @http.route('/api/v1/finance/entries/summary', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def summary_entries(self, **_):
        """All tile counts for the list filters, independently of its selected state and page."""
        require_capability('finance.entries.read')
        args = request.httprequest.args
        return state_summary('account.move', _entries_domain(args, include_state=False), ('draft', 'posted', 'cancel'))

    @http.route('/api/v1/finance/entries/<int:entry_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_entry(self, entry_id):
        require_capability('finance.entries.read')
        return dump_entry_detail(_find_readable_entry(entry_id))

    @http.route('/api/v1/finance/entries', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.manage')
    @idempotent
    def create_entry(self, **payload):
        parsed = parse_entry_create(payload)
        values = _entry_values(parsed, request.env.company)
        values.update({'move_type': 'entry', 'company_id': request.env.company.id})
        journal = request.env['account.journal'].browse(values['journal_id'])
        require_open_period(values['date'], journal, company=request.env.company)
        written = tuple(values)  # account.move.create renames and adds keys in place
        entry = attempt(lambda: request.env['account.move'].create(values), day=values['date'], journal=journal, company=request.env.company)
        request.env['liwan.finance.audit.event']._liwan_log(
            'entry_created', entry, fields_written=written, outcome=entry.state,
        )
        return request.make_json_response(dump_entry_detail(entry), status=201)

    @http.route('/api/v1/finance/entries/<int:entry_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_entry(self, entry_id, **payload):
        require_capability('finance.entries.manage')
        entry = _find_entry(entry_id)
        require_nonempty(payload)
        require_state(entry, 'draft', 'not_draft')
        parsed = parse_entry_patch(payload)
        if 'lines' in parsed:
            require_plain_distributions(entry.line_ids)
        values = _entry_values(parsed, entry.company_id, entry.line_ids.mapped('analytic_distribution'))
        day = values.get('date') or entry.date
        journal = request.env['account.journal'].browse(values.get('journal_id') or entry.journal_id.id)
        require_open_period(day, journal, company=entry.company_id)
        written = tuple(values)  # account.move.write adds is_manually_modified in place
        attempt(lambda: entry.write(values), day=day, journal=journal, company=entry.company_id)
        request.env['liwan.finance.audit.event']._liwan_log(
            'entry_changed', entry, fields_written=written, outcome=entry.state,
        )
        return dump_entry_detail(entry)

    @http.route('/api/v1/finance/entries/<int:entry_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def delete_entry(self, entry_id, **_):
        require_capability('finance.entries.manage')
        entry = _find_entry(entry_id)
        require_state(entry, 'draft', 'not_draft')
        company = entry.company_id
        attempt(entry.unlink, day=entry.date, journal=entry.journal_id, company=company)
        request.env['liwan.finance.audit.event']._liwan_log(
            'entry_deleted', entry, fields_written=('unlink',), outcome='deleted', company=company,
        )
        return request.make_json_response('', status=204)

    @http.route('/api/v1/finance/entries/<int:entry_id>/post', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def post_entry(self, entry_id, **_):
        require_capability('finance.entries.post')
        entry = _find_entry(entry_id)
        require_state(entry, 'draft', 'not_draft')
        require_open_period(entry.date, entry.journal_id, company=entry.company_id)
        attempt(entry.action_post, day=entry.date, journal=entry.journal_id, company=entry.company_id)
        request.env['liwan.finance.audit.event']._liwan_log(
            'entry_posted', entry, fields_written=('state',), outcome=entry.state,
        )
        return dump_entry_detail(entry)

    @http.route('/api/v1/finance/entries/<int:entry_id>/reset-to-draft', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def reset_entry_to_draft(self, entry_id, **_):
        require_capability('finance.entries.post')
        entry = _find_entry(entry_id)
        if entry.state == 'draft':
            raise ApiError(422, 'invalid_state', 'the entry is already a draft')
        if entry._liwan_is_asset_linked_entry():
            raise ApiError(
                422, 'asset_linked_entry',
                'an entry linked to a fixed asset cannot be reset to draft; reverse it from the asset',
            )
        _require_no_reconciliations(entry)
        attempt(entry.button_draft, day=entry.date, journal=entry.journal_id, company=entry.company_id)
        request.env['liwan.finance.audit.event']._liwan_log(
            'entry_reset_to_draft', entry, fields_written=('state',), outcome=entry.state,
        )
        return dump_entry_detail(entry)

    @http.route('/api/v1/finance/entries/<int:entry_id>/unreconcile', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def unreconcile_entry(self, entry_id, **_):
        """Remove the reconciliation of the entry's lines (Odoo's public ``remove_move_reconcile``)."""
        require_capability('finance.entries.post')
        entry = _find_entry(entry_id)
        lines = _reconciled_lines(entry)
        if not lines:
            raise ApiError(422, 'invalid_state', 'the entry has no reconciled lines')
        counterparts = (lines.matched_debit_ids.debit_move_id | lines.matched_credit_ids.credit_move_id).move_id
        attempt((entry | counterparts)._liwan_require_open_journal)
        for move in entry | counterparts:
            require_open_period(move.date, move.journal_id, company=move.company_id)
        attempt(lines.remove_move_reconcile, day=entry.date, journal=entry.journal_id, company=entry.company_id)
        request.env['liwan.finance.audit.event']._liwan_log(
            'entry_unreconciled', entry, fields_written=('reconciled',), outcome=entry.state,
        )
        return dump_entry_detail(entry)
