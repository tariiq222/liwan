# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2 import IntegrityError

from odoo import Command, http
from odoo.exceptions import MissingError
from odoo.http import request

from .analytic_support import require_plain_distributions
from .common import list_page, require_finance_module
from .finance_entries import _entry_values, _find_entry, line_references
from .finance_invoices import _find_invoice
from .finance_partners import company_partners_domain
from .idempotency import delivery_id, idempotent, require_delivery_capability
from .write_support import company_records, require_state
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models import approval_control as control
from odoo.addons.liwan_finance.models.posting_gate import attempt, require_open_period
from odoo.addons.liwan_finance.serializers.entry import dump_entry_detail
from odoo.addons.liwan_finance.serializers.invoice import dump_invoice_detail
from odoo.addons.liwan_finance.serializers.parsing import reject_unknown
from odoo.addons.liwan_finance.serializers.recurring import (
    dump_template,
    dump_template_detail,
    parse_generation,
    parse_schedule,
    parse_template,
)

TEMPLATE = 'account.move.template'
MANAGE = 'finance.entries.manage'
POST = 'finance.entries.post'


def _template(template_id, *, write=False):
    template = request.env[TEMPLATE].search([('id', '=', template_id), ('company_id', 'in', request.env.companies.ids)], limit=1)
    if not template:
        raise MissingError(request.env._('Entry template not found.'))
    company = template.company_id
    require_delivery_capability(company, MANAGE if write else 'finance.entries.read')
    if write:
        control.lock_policies(company)
        control.lock(template)
    require_finance_module('recurring', company)
    return template.with_company(company)


def _check_template_delivery(body, **_):
    _template(delivery_id(body), write=True)


def _check_entry_delivery(body, template_id, **payload):
    company = _template(template_id, write=True).company_id
    if _find_entry(delivery_id(body)).company_id != company:
        raise MissingError(request.env._('Entry not found.'))
    if 'schedule' in payload:
        require_delivery_capability(company, POST)


def _template_values(payload, template=None):
    parsed = parse_template(payload, patch=bool(template))
    company = template.company_id if template else request.env.company
    lines = parsed.pop('lines', None)
    values = _entry_values(parsed, company)
    if 'name' in parsed:
        values['name'] = parsed['name']
    if lines:
        if template:
            require_plain_distributions(template.line_ids)
        stored = template.line_ids.mapped('analytic_distribution') if template else ()
        commands = []
        for index, line in enumerate(lines):
            refs = line_references(line, index, company, stored)
            commands.append(Command.create({**line, **refs}))
        values['line_ids'] = commands
    return values


def _save_template(values, template=None):
    company = template.company_id if template else request.env.company
    if 'name' in values and request.env[TEMPLATE].with_context(active_test=False).search_count([
        ('company_id', '=', company.id), ('name', '=', values['name']), ('id', '!=', template.id if template else False),
    ]):
        raise ApiError(422, 'name_taken', 'This template name is already used', field='name')
    try:
        with request.env.cr.savepoint():
            if template:
                if 'line_ids' in values:
                    template.line_ids.unlink()
                attempt(lambda: template.write(values))
                record = template
            else:
                record = attempt(lambda: request.env[TEMPLATE].create(values))
    except IntegrityError as error:
        if not (error.diag.constraint_name or '').endswith('_name_company_unique'):
            raise
        raise ApiError(422, 'name_taken', 'This template name is already used', field='name') from None
    request.env['liwan.finance.audit.event']._liwan_log(
        'entry_template_changed' if template else 'entry_template_created', record, fields_written=values,
    )
    return dump_template_detail(record)


def _schedule(move, values):
    attempt(lambda: move.write(values))
    request.env['liwan.finance.audit.event']._liwan_log('schedule_set', move, fields_written=values, outcome=move.auto_post)


def _change_schedule(move, payload, *, stop=False):
    family = 'entries' if move.move_type == 'entry' else 'invoices'
    require_delivery_capability(move.company_id, f"finance.{family}.{'manage' if stop else 'post'}")
    control.lock_documents(move)
    attempt(move._liwan_require_open_journal)
    require_state(move, 'draft', 'not_draft')
    attempt(move._liwan_require_schedulable)
    if stop:
        reject_unknown(payload, ())
        attempt(lambda: move._liwan_stop_schedule('manual'))
    else:
        _schedule(move, parse_schedule(payload, move.date))
    return dump_entry_detail(move) if family == 'entries' else dump_invoice_detail(move)


class FinanceRecurringController(http.Controller):
    @http.route('/api/v1/finance/entry-templates', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.entries.read')
    def list_entry_templates(self, **_):
        require_finance_module('recurring')
        companies = request.env.companies.filtered(lambda company: request.env['liwan.finance.settings']._liwan_module_enabled(
            'recurring', company,
        ) and request.env['liwan.access.service']._liwan_has_capability(request.env.user, 'finance.entries.read', company=company))
        domain = [('company_id', 'in', companies.ids)]
        query = request.httprequest.args.get('q', '').strip()
        if query:
            domain += ['|', ('name', 'ilike', query), ('ref', 'ilike', query)]
        return list_page(TEMPLATE, domain, lambda templates: [dump_template(template) for template in templates])

    @http.route('/api/v1/finance/entry-templates/<int:template_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.entries.read')
    def get_entry_template(self, template_id):
        return dump_template_detail(_template(template_id))

    @http.route('/api/v1/finance/entry-templates', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.manage')
    @idempotent(guard=_check_template_delivery)
    def create_entry_template(self, **payload):
        control.lock_policies(request.env.company)
        require_finance_module('recurring')
        values = _template_values(payload)
        values['company_id'] = request.env.company.id
        return request.make_json_response(_save_template(values), status=201)

    @http.route('/api/v1/finance/entry-templates/<int:template_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.manage')
    def patch_entry_template(self, template_id, **payload):
        template = _template(template_id, write=True)
        return _save_template(_template_values(payload, template), template)

    @http.route('/api/v1/finance/entry-templates/<int:template_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.manage')
    def delete_entry_template(self, template_id):
        template = _template(template_id, write=True)
        request.env['liwan.finance.audit.event']._liwan_log('entry_template_deleted', template)
        attempt(template.unlink)
        return request.make_json_response('', status=204)

    @http.route('/api/v1/finance/entry-templates/<int:template_id>/entries', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.manage')
    @idempotent(guard=_check_entry_delivery)
    def generate_entry(self, template_id, **payload):
        template = _template(template_id, write=True)
        company = template.company_id
        if 'schedule' in payload:
            require_delivery_capability(company, POST)
        parsed = parse_generation(payload)
        schedule = parsed.pop('schedule')
        partner_id = parsed.pop('partner_id')
        partner = company_records('res.partner', [partner_id], 'partner_id', company_partners_domain(company)) if partner_id else request.env['res.partner']
        require_open_period(parsed['day'], template.journal_id, company=company)
        if any(template.line_ids.mapped('analytic_distribution')):
            require_finance_module('analytic', company)
        entry = attempt(lambda: template._liwan_generate_entry(partner=partner, **parsed))
        request.env['liwan.finance.audit.event']._liwan_log('entry_created', entry, outcome=f'template:{template.id}')
        if schedule:
            _schedule(entry, schedule)
        return request.make_json_response(dump_entry_detail(entry), status=201)

    @http.route('/api/v1/finance/entries/<int:entry_id>/schedule', type='json2', auth='user', methods=['PUT'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.post')
    def schedule_entry(self, entry_id, **payload):
        return _change_schedule(_find_entry(entry_id), payload)

    @http.route('/api/v1/finance/entries/<int:entry_id>/schedule', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.manage')
    def unschedule_entry(self, entry_id, **payload):
        return _change_schedule(_find_entry(entry_id), payload, stop=True)

    @http.route('/api/v1/finance/invoices/<int:invoice_id>/schedule', type='json2', auth='user', methods=['PUT'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.post')
    def schedule_invoice(self, invoice_id, **payload):
        return _change_schedule(_find_invoice(invoice_id), payload)

    @http.route('/api/v1/finance/invoices/<int:invoice_id>/schedule', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.manage')
    def unschedule_invoice(self, invoice_id, **payload):
        return _change_schedule(_find_invoice(invoice_id), payload, stop=True)
