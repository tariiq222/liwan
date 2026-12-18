# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/expenses/categories: the company's value list of expense categories."""
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_hr.controllers.common import unique_conflict
from odoo.addons.liwan_hr.serializers.expenses.category import (
    dump_category,
    parse_category_create,
    parse_category_patch,
)

CATEGORY = 'liwan.hr.expense.category'
DUPLICATE = 'an expense category with this name already exists'


def _audit(action, row, before=None):
    request.env['liwan.hr.audit.event']._liwan_log(action, row, before=before)


class HrExpenseCategoryController(http.Controller):

    @http.route('/api/v1/hr/expenses/categories', type='json2', auth='user', methods=['GET'], readonly=False)
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', operation='read')
    @requires_capability(
        'hr.expenses.submit', 'hr.expenses.approve', 'hr.expenses.post', 'hr.expenses.config', match='any',
    )
    def list_categories(self, **_):
        # Archived categories stay selectable on the settings card, hidden everywhere else.
        archived = request.httprequest.args.get('active') == 'all'
        rows = request.env[CATEGORY].with_context(active_test=not archived).search(
            [('company_id', '=', request.env.company.id)],
        )
        return {'items': [dump_category(row) for row in rows], 'total': len(rows)}

    @http.route('/api/v1/hr/expenses/categories', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', operation='write')
    @requires_capability('hr.expenses.config')
    def create_category(self, **payload):
        vals = parse_category_create(payload, request.env[CATEGORY])
        with unique_conflict(DUPLICATE):
            row = request.env[CATEGORY].create({**vals, 'company_id': request.env.company.id})
        _audit('expense_category_created', row)
        return request.make_json_response(dump_category(row), status=201)

    @http.route(
        '/api/v1/hr/expenses/categories/<int:category_id>', type='json2', auth='user', methods=['PATCH'],
        readonly=False,
    )
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', operation='write')
    @requires_capability('hr.expenses.config')
    def patch_category(self, category_id, **payload):
        revision, vals = parse_category_patch(payload, request.env[CATEGORY])
        row = request.env[CATEGORY].with_context(active_test=False).search([
            ('id', '=', category_id), ('company_id', '=', request.env.company.id),
        ], limit=1)
        if not row:
            raise MissingError(request.env._('liwan.hr.expense.category %(id)s does not exist', id=category_id))
        before = request.env['liwan.hr.audit.event']._liwan_policy_snapshot(row)
        with unique_conflict(DUPLICATE):
            row._liwan_save(revision, vals)
        _audit('expense_category_changed', row, before)
        return dump_category(row)
