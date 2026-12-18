# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/expenses/finance-settings: the journal and the accounts a company's expenses are booked to."""
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_finance.controllers.write_support import company_records
from odoo.addons.liwan_hr.serializers.assets.common import reject_unknown

FEATURES = ('hr.enabled', 'hr.expenses', 'finance.enabled')
SETTINGS = 'liwan.hr.expense.settings'
FIELDS = ('journal_id', 'employee_payable_account_id', 'custody_account_id')


def _current():
    return request.env[SETTINGS]._liwan_current() or request.env[SETTINGS].new({'company_id': request.env.company.id})


def _dump(settings):
    return {
        'journal': ref(settings.journal_id),
        'employee_payable_account': ref(settings.employee_payable_account_id),
        'custody_account': ref(settings.custody_account_id),
    }


def _values(payload):
    """The ORM values of the request: each field it names, a record of the company or None to clear it."""
    reject_unknown(payload, FIELDS)
    if not payload:
        raise ApiError(422, 'invalid', 'send at least one field to change', field='journal_id')
    company = request.env.company
    values = {}
    for name, value in payload.items():
        record_id = None if value is None else parse_positive_int(value, name)
        if record_id is None:
            values[name] = False
        elif name == 'journal_id':
            values[name] = company_records('account.journal', [record_id], name, [('company_id', '=', company.id), ('type', '=', 'general')]).id
        else:
            values[name] = company_records('account.account', [record_id], name, [('company_ids', 'in', [company.id])]).id
    return values


class HrExpenseFinanceSettingsController(http.Controller):

    @http.route('/api/v1/hr/expenses/finance-settings', type='json2', auth='user', methods=['GET'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='read')
    @requires_capability('hr.expenses.config', 'hr.expenses.post', 'finance.setup.read', match='any')
    def get_finance_settings(self, **_):
        return _dump(_current())

    @http.route('/api/v1/hr/expenses/finance-settings', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.config')
    def patch_finance_settings(self, **payload):
        return _dump(request.env[SETTINGS].action_save_finance(_values(payload)))
