# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, http
from odoo.exceptions import MissingError
from odoo.http import request

from .analytic_support import distribution_values, require_plain_distributions
from .common import list_page, parse_choice, require_capability
from .finance_bank import LEFTOVER_EXCLUDED_TYPES, STATEMENT_JOURNAL_TYPES
from .finance_partners import company_partners_domain
from .write_support import company_records, require_active_accounts
from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    parse_positive_int,
    requires_feature,
)
from odoo.addons.liwan_finance.models.approval_control import lock
from odoo.addons.liwan_finance.models.posting_gate import attempt
from odoo.addons.liwan_finance.serializers.reconcile_model import (
    current_conditions,
    dump_reconcile_model,
    dump_reconcile_models,
    normalized_conditions,
    parse_rule_create,
    parse_rule_patch,
    validate_conditions,
)

CONDITION_KEYS = frozenset({
    'match_journal_ids', 'match_partner_ids', 'match_amount', 'match_amount_min', 'match_amount_max', 'match_label', 'match_label_param',
})
NO_CONDITIONS = {
    'match_journal_ids': [], 'match_partner_ids': [], 'match_amount': None, 'match_amount_min': 0.0, 'match_amount_max': 0.0,
    'match_label': None, 'match_label_param': '',
}


def _find_rule(rule_id):
    rule = request.env['account.reconcile.model'].with_context(active_test=False).search(
        [('id', '=', rule_id), ('company_id', 'in', request.env.companies.ids)], limit=1,
    )
    if not rule:
        raise MissingError(request.env._('account.reconcile.model %(id)s does not exist', id=rule_id))
    return rule


def _drop_pending_proposals(rule):
    """The proposals of ``rule`` still waiting for a person: its conditions or lines are no longer those that made them."""
    proposals = request.env['liwan.finance.bank.proposal'].search([('reconcile_model_id', '=', rule.id), ('state', '=', 'pending')])
    lock(proposals)
    proposals.unlink()


def _condition_values(state, company):
    """The ORM values of the conditions in ``state``, its journals and partners resolved in ``company``."""
    journals = company_records(
        'account.journal', state['match_journal_ids'], 'match_journal_ids',
        [('company_id', '=', company.id), ('type', 'in', STATEMENT_JOURNAL_TYPES)],
    )
    partners = company_records('res.partner', state['match_partner_ids'], 'match_partner_ids', company_partners_domain(company))
    return {
        'match_journal_ids': [Command.set(journals.ids)], 'match_partner_ids': [Command.set(partners.ids)],
        'match_amount': state['match_amount'] or False, 'match_amount_min': state['match_amount_min'],
        'match_amount_max': state['match_amount_max'], 'match_label': state['match_label'] or False,
        'match_label_param': state['match_label_param'],
    }


def _line_values(item, index, company):
    """The ORM values of one counterpart line; the account, partner, taxes and cost centers are resolved in ``company``."""
    prefix = f'lines[{index}].'
    values = {key: item[key] for key in ('sequence', 'amount_type', 'amount_string') if key in item}
    values['account_id'] = company_records(
        'account.account', [item['account_id']], prefix + 'account_id',
        [*request.env['account.account']._check_company_domain(company), ('account_type', 'not in', (*LEFTOVER_EXCLUDED_TYPES, 'off_balance'))],
    ).id
    values['partner_id'] = company_records(
        'res.partner', [item['partner_id']], prefix + 'partner_id', company_partners_domain(company),
    ).id if item.get('partner_id') else False
    values['label'] = item.get('label') or False
    values['tax_ids'] = [Command.set(company_records(
        'account.tax', item.get('tax_ids', []), prefix + 'tax_ids',
        [*request.env['account.tax']._check_company_domain(company), ('type_tax_use', 'in', ('sale', 'purchase'))],
    ).ids)]
    values['analytic_distribution'] = distribution_values(item.get('analytic_distribution'), prefix + 'analytic_distribution', company)
    return values


def _line_commands(items, company):
    return [Command.create(_line_values(item, index, company)) for index, item in enumerate(items)]


class FinanceReconcileModelController(http.Controller):
    """The bank reconciliation rules of a company, over stock ``account.reconcile.model``.

    A rule is always manual: matching only ever proposes it for a person to confirm (``auto_match_scope``), so the API
    neither reads nor writes the stock trigger.
    """

    @http.route('/api/v1/finance/reconcile-models', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_reconcile_models(self, **_):
        """The rules of the current company (``archived=true`` for the archived ones), filtered by ``journal_id`` and ``q``."""
        require_capability('finance.bank.read')
        args = request.httprequest.args
        archived = parse_choice(args.get('archived'), {'true', 'false'}, 'archived') == 'true'
        domain = [('company_id', '=', request.env.company.id), ('active', '=', not archived)]
        if args.get('journal_id'):
            domain.append(('search_journal_id', '=', parse_positive_int(args['journal_id'], 'journal_id')))
        if args.get('q'):
            domain.append(('name', 'ilike', args['q']))
        return list_page('account.reconcile.model', domain, dump_reconcile_models)

    @http.route('/api/v1/finance/reconcile-models/<int:rule_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_reconcile_model(self, rule_id, **_):
        require_capability('finance.bank.read')
        return dump_reconcile_model(_find_rule(rule_id))

    @http.route('/api/v1/finance/reconcile-models', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def create_reconcile_model(self, **payload):
        require_capability('finance.bank.manage')
        company = request.env.company
        parsed = parse_rule_create(payload)
        state = normalized_conditions(parsed, NO_CONDITIONS)
        validate_conditions(state)
        values = {
            'name': parsed['name'], 'company_id': company.id, 'trigger': 'manual',
            **({'sequence': parsed['sequence']} if 'sequence' in parsed else {}),
            **_condition_values(state, company), 'line_ids': _line_commands(parsed['lines'], company),
        }
        rule = attempt(lambda: request.env['account.reconcile.model'].create(values))
        request.env['liwan.finance.audit.event']._liwan_log('reconcile_model_created', rule, fields_written=values)
        return request.make_json_response(dump_reconcile_model(rule), status=201)

    @http.route('/api/v1/finance/reconcile-models/<int:rule_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_reconcile_model(self, rule_id, **payload):
        """Corrects a rule; a body with ``lines`` replaces all its counterpart lines.

        A change of its conditions or lines removes the proposals of it still waiting for a person: they were made by the
        rule as it was."""
        require_capability('finance.bank.manage')
        rule = _find_rule(rule_id)
        parsed = parse_rule_patch(payload)
        values = {key: parsed[key] for key in ('name', 'sequence') if key in parsed}
        if CONDITION_KEYS & parsed.keys():
            state = normalized_conditions(parsed, current_conditions(rule))
            validate_conditions(state)
            values.update(_condition_values(state, rule.company_id))
        if 'lines' in parsed:
            require_plain_distributions(rule.line_ids)
            values['line_ids'] = [*(Command.delete(line.id) for line in rule.line_ids), *_line_commands(parsed['lines'], rule.company_id)]
        attempt(lambda: rule.write(values))
        if CONDITION_KEYS & parsed.keys() or 'lines' in parsed:
            _drop_pending_proposals(rule)
        request.env['liwan.finance.audit.event']._liwan_log('reconcile_model_changed', rule, fields_written=values)
        return dump_reconcile_model(rule)

    @http.route('/api/v1/finance/reconcile-models/<int:rule_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def archive_reconcile_model(self, rule_id, **_):
        """An archived rule proposes nothing; the proposals of it still waiting for a person are removed."""
        require_capability('finance.bank.manage')
        rule = _find_rule(rule_id)
        rule.active = False
        _drop_pending_proposals(rule)
        request.env['liwan.finance.audit.event']._liwan_log('reconcile_model_archived', rule)
        return dump_reconcile_model(rule)

    @http.route('/api/v1/finance/reconcile-models/<int:rule_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def unarchive_reconcile_model(self, rule_id, **_):
        require_capability('finance.bank.manage')
        rule = _find_rule(rule_id)
        require_active_accounts(rule.line_ids)
        rule.active = True
        request.env['liwan.finance.audit.event']._liwan_log('reconcile_model_unarchived', rule)
        return dump_reconcile_model(rule)
