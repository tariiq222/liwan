# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from math import isclose

from psycopg2.errors import UniqueViolation

from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from .common import (
    filter_domain,
    parse_choice,
    parse_day,
    require_finance_module,
)
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    requires_feature,
)
from odoo.addons.liwan_finance.models.approval_control import lock
from odoo.addons.liwan_finance.models.fx_rate import (
    require_rate_open,
    require_unused_currency,
)
from odoo.addons.liwan_finance.serializers.currency import (
    dump_currencies,
    dump_rate,
    parse_rate,
)
from odoo.addons.liwan_finance.serializers.parsing import parse_bool, reject_unknown


def require_root(key):
    """The root company the catalog belongs to, after checking membership and capability there."""
    env = request.env
    root = env.company.root_id
    if root not in env.user.company_ids:
        raise ApiError(403, 'forbidden', 'This permission is required in the root company.')
    if not env['liwan.access.service'].with_company(root)._liwan_has_capability(env.user, key, company=root):
        raise ApiError(403, 'forbidden', 'This permission is required in the root company.')
    return root.with_company(root)


def _currency(code):
    if not re.fullmatch(r'[A-Z]{3}', code):
        raise ApiError(422, 'invalid', 'Expected a three-letter ISO currency code.', field='code')
    currency = request.env['res.currency'].with_context(active_test=False).search([('name', '=', code)], limit=1)
    if not currency:
        raise MissingError(request.env._('Currency not found'))
    return currency


def _rate(rate_id, root):
    row = request.env['res.currency.rate'].with_company(root).search([
        ('id', '=', rate_id), ('company_id', 'in', [False, root.id]),
    ], limit=1)
    if not row:
        raise MissingError(request.env._('Rate not found'))
    return row


def _audit_rate(value):
    return f'{value:.12g}'


def _require_editable_rate(row, root):
    if not row.company_id:
        raise ApiError(403, 'forbidden', 'Global rates are read-only.')
    lock(row.currency_id)
    lock(row)
    require_rate_open(root, row.currency_id, row.name)


class FinanceCurrencyController(http.Controller):
    @http.route('/api/v1/finance/currencies', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def currencies(self, **_):
        root = require_root('finance.currency.read')
        require_finance_module('multi_currency', root)
        active = parse_choice(request.httprequest.args.get('active'), ('true', 'false'), 'active')
        domain = [('active', '=', active == 'true')] if active else []
        currencies = request.env['res.currency'].with_context(active_test=False).search(domain, order='name')
        return {'items': dump_currencies(root, currencies), 'total': len(currencies)}

    @http.route('/api/v1/finance/currencies/<string:code>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_currency(self, code, **payload):
        root = require_root('finance.currency.manage')
        currency = _currency(code)
        require_finance_module('multi_currency', root)
        reject_unknown(payload, ('active', 'expected_active'))
        active = parse_bool(payload.get('active'), 'active')
        lock(currency)
        if currency.active != parse_bool(payload.get('expected_active'), 'expected_active'):
            raise ApiError(409, 'conflict', 'The currency status has changed.')
        if active != currency.active:
            if not active:
                require_unused_currency(root, currency)
            currency.with_company(root).active = active
            request.env['liwan.finance.audit.event'].with_company(root)._liwan_log(
                'fx_currency_activated' if active else 'fx_currency_deactivated', currency, ('active',), company=root,
            )
        return dump_currencies(root, currency)[0]

    @http.route('/api/v1/finance/currencies/<string:code>/rates', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def rates(self, code, **_):
        root = require_root('finance.currency.read')
        currency = _currency(code)
        require_finance_module('multi_currency', root)
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = [('currency_id', '=', currency.id), ('company_id', 'in', [root.id, False]),
                  *filter_domain({key: args.get(key) for key in ('date_from', 'date_to')}, 'name')]
        model = request.env['res.currency.rate'].with_company(root)
        rows = model.search(domain, order='name desc, company_id.id, id desc', limit=limit, offset=offset)
        return {'items': [dump_rate(row) for row in rows], 'total': model.search_count(domain)}

    @http.route('/api/v1/finance/currencies/<string:code>/rates', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def create_rate(self, code, **payload):
        root = require_root('finance.currency.manage')
        currency = _currency(code)
        require_finance_module('multi_currency', root)
        reject_unknown(payload, ('date', 'rate'))
        day = parse_day(payload.get('date'), 'date')
        rate = parse_rate(payload.get('rate'))
        lock(currency)
        model = request.env['res.currency.rate'].with_company(root)
        require_rate_open(root, currency, day)
        duplicate = ApiError(409, 'rate_exists', 'This currency already has a rate for the date.', field='date')
        if model.search_count([('currency_id', '=', currency.id), ('name', '=', day), ('company_id', '=', root.id)], limit=1):
            raise duplicate
        try:
            with request.env.cr.savepoint():
                row = model.create({'currency_id': currency.id, 'company_id': root.id, 'name': day, 'inverse_company_rate': rate})
        except UniqueViolation as exc:
            raise duplicate from exc
        request.env['liwan.finance.audit.event'].with_company(root)._liwan_log(
            'fx_rate_created', row, ('date', 'rate'), outcome=_audit_rate(rate), company=root,
        )
        return request.make_json_response(dump_rate(row), status=201)

    @http.route('/api/v1/finance/currency-rates/<int:rate_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_rate(self, rate_id, **payload):
        root = require_root('finance.currency.manage')
        row = _rate(rate_id, root)
        require_finance_module('multi_currency', root)
        _require_editable_rate(row, root)
        reject_unknown(payload, ('rate', 'expected_rate'))
        rate = parse_rate(payload.get('rate'))
        before = row.inverse_company_rate
        if not isclose(before, parse_rate(payload.get('expected_rate'), 'expected_rate'), rel_tol=1e-14):
            raise ApiError(409, 'conflict', 'The exchange rate has changed.')
        row.with_company(root).inverse_company_rate = rate
        request.env['liwan.finance.audit.event'].with_company(root)._liwan_log(
            'fx_rate_updated', row, ('rate',), outcome=f'{_audit_rate(before)}>{_audit_rate(rate)}', company=root,
        )
        return dump_rate(row)

    @http.route('/api/v1/finance/currency-rates/<int:rate_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def delete_rate(self, rate_id, **payload):
        root = require_root('finance.currency.manage')
        row = _rate(rate_id, root)
        require_finance_module('multi_currency', root)
        _require_editable_rate(row, root)
        reject_unknown(payload, ())
        request.env['liwan.finance.audit.event'].with_company(root)._liwan_log(
            'fx_rate_deleted', row, ('rate',), outcome=_audit_rate(row.inverse_company_rate), company=root,
        )
        row.with_company(root).unlink()
        return request.make_json_response('', status=204)
