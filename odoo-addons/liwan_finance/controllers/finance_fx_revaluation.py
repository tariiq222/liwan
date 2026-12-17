# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import fields, http
from odoo.exceptions import MissingError
from odoo.http import request

from .common import parse_day, require_capability, require_finance_module
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    require_capabilities,
    requires_feature,
)
from odoo.addons.liwan_finance.models.fx_basis import preview
from odoo.addons.liwan_finance.models.fx_revaluation import FX, MANAGE
from odoo.addons.liwan_finance.models.posting_gate import attempt
from odoo.addons.liwan_finance.serializers.fx_revaluation import (
    dump_detail,
    dump_preview,
    dump_run,
)
from odoo.addons.liwan_finance.serializers.parsing import reject_unknown


def _company():
    env = request.env
    company = env.company
    if not env['liwan.access.service']._liwan_has_capability(env.user, 'finance.currency.read', company=company):
        raise ApiError(403, 'forbidden', 'Currency access is required in this company.')
    require_finance_module('multi_currency', company)
    return company


def _require_manage(company):
    access = request.env['liwan.access.service']
    if (not access._liwan_has_capability(request.env.user, 'finance.currency.manage', company=company)
            or not access._liwan_has_capability(request.env.user, 'finance.entries.post', company=company)):
        raise ApiError(403, 'forbidden', 'Managing revaluations requires currency management and entry posting rights.')


def _find_run(run_id):
    run = request.env[FX].search([('id', '=', run_id), ('company_id', 'in', request.env.companies.ids)], limit=1)
    if not run:
        raise MissingError(request.env._('Revaluation not found.'))
    return run


def _run(run_id):
    run = _find_run(run_id)
    if not request.env['liwan.access.service']._liwan_has_capability(request.env.user, 'finance.currency.read', company=run.company_id):
        raise ApiError(403, 'forbidden', 'Currency access is required in this company.')
    require_finance_module('multi_currency', run.company_id)
    return run


def _run_manage(run_id):
    run = _find_run(run_id)
    _require_manage(run.company_id)
    require_finance_module('multi_currency', run.company_id)
    return run


def _day(company, value):
    day = parse_day(value, 'date')
    if day > fields.Date.context_today(company.with_context(tz=company.partner_id.tz or 'UTC')):
        raise ApiError(422, 'invalid', 'Revaluation cannot be future-dated.', field='date')
    return day


class FinanceFxController(http.Controller):
    @http.route('/api/v1/finance/fx-revaluations', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_runs(self, **_):
        company = _company()
        domain = [('company_id', '=', company.id)]
        model = request.env[FX]
        limit, offset = parse_page(request.httprequest.args)
        runs = model.search(domain, limit=limit, offset=offset)
        return {'items': [dump_run(run) for run in runs], 'total': model.search_count(domain)}

    @http.route('/api/v1/finance/fx-revaluations/preview', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def preview_run(self, **_):
        company = _company()
        args = request.httprequest.args
        return dump_preview(company, preview(company, _day(company, args.get('date'))), *parse_page(args))

    @http.route('/api/v1/finance/fx-revaluations', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def post_run(self, **payload):
        company = request.env.company
        _require_manage(company)
        require_finance_module('multi_currency', company)
        reject_unknown(payload, ('date', 'basis_digest'))
        day = _day(company, payload.get('date'))
        digest = payload.get('basis_digest')
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ApiError(422, 'invalid', 'A preview digest is required.', field='basis_digest')
        run = attempt(lambda: request.env[FX]._liwan_run(company, day, digest), day=day, company=company)
        return request.make_json_response(dump_detail(run, *parse_page(request.httprequest.args)), status=201)

    @http.route('/api/v1/finance/fx-revaluations/<int:run_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_run(self, run_id, **_):
        require_capability('finance.currency.read')
        return dump_detail(_run(run_id), *parse_page(request.httprequest.args))

    @http.route('/api/v1/finance/fx-revaluations/<int:run_id>/cancel', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def cancel_run(self, run_id, **payload):
        require_capabilities(*MANAGE)
        run = _run_manage(run_id)
        reject_unknown(payload, ('revision', 'reason'))
        reason, revision = payload.get('reason'), payload.get('revision')
        if not isinstance(reason, str) or not reason.strip():
            raise ApiError(422, 'invalid', 'A cancellation reason is required.', field='reason')
        if type(revision) is not int or revision < 1:
            raise ApiError(422, 'invalid', 'A positive revision is required.', field='revision')
        attempt(lambda: run._liwan_cancel(revision, reason.strip()), day=run.date, company=run.company_id)
        return dump_detail(run, *parse_page(request.httprequest.args))
