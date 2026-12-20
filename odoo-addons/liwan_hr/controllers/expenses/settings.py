# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/expenses/settings: how claims are approved, when a receipt is required, whether custody is used."""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_hr.models.expense_constants import EXPENSE_CAPABILITIES
from odoo.addons.liwan_hr.serializers.expenses.settings import (
    dump_settings,
    parse_settings_patch,
)

SETTINGS = 'liwan.hr.expense.settings'


def current_settings():
    """The company's saved policy, or an unsaved record holding the defaults."""
    return request.env[SETTINGS]._liwan_current() or request.env[SETTINGS].new({'company_id': request.env.company.id})


class HrExpenseSettingsController(http.Controller):

    @http.route('/api/v1/hr/expenses/settings', type='json2', auth='user', methods=['GET'], readonly=False)
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', operation='read')
    @requires_capability(*EXPENSE_CAPABILITIES, match='any')
    def get_settings(self, **_):
        return dump_settings(current_settings())

    @http.route('/api/v1/hr/expenses/settings', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', operation='write')
    @requires_capability('hr.expenses.config')
    def patch_settings(self, **payload):
        vals, revision = parse_settings_patch(payload, current_settings())
        model = request.env[SETTINGS]
        before = request.env['liwan.hr.audit.event']._liwan_policy_snapshot(model._liwan_current())
        row = model.action_save(vals, revision)
        request.env['liwan.hr.audit.event']._liwan_log('expense_settings_changed', row, before)
        return dump_settings(row)
