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
from odoo.addons.liwan_hr.controllers.expenses.settings import current_settings
from odoo.addons.liwan_hr.serializers.assets.common import reject_unknown
from odoo.addons.liwan_hr.serializers.expenses.settings import parse_settings_revision
from odoo.addons.liwan_hr_expense_finance.models.expense_settings import FINANCE_FIELDS

FEATURES = ('hr.enabled', 'hr.expenses', 'finance.enabled')


def _dump(settings):
    return {
        'journal': ref(settings.journal_id),
        'employee_payable_account': ref(settings.employee_payable_account_id),
        'custody_account': ref(settings.custody_account_id),
        'revision': settings.revision if settings.id else 0,
    }


def _values(payload):
    """``(values, revision)`` of the request: each field it names, a record of the company or None to clear it."""
    reject_unknown(payload, (*FINANCE_FIELDS, 'revision'))
    revision = parse_settings_revision(payload)
    changes = {name: value for name, value in payload.items() if name != 'revision'}
    if not changes:
        raise ApiError(422, 'invalid', 'send at least one field to change', field='journal_id')
    company = request.env.company
    values = {}
    for name, value in changes.items():
        record_id = None if value is None else parse_positive_int(value, name)
        if record_id is None:
            values[name] = False
        elif name == 'journal_id':
            values[name] = company_records('account.journal', [record_id], name, [('company_id', '=', company.id), ('type', '=', 'general')]).id
        else:
            values[name] = company_records('account.account', [record_id], name, request.env['account.account']._check_company_domain(company)).id
    return values, revision


class HrExpenseFinanceSettingsController(http.Controller):

    @http.route('/api/v1/hr/expenses/finance-settings', type='json2', auth='user', methods=['GET'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='read')
    @requires_capability('hr.expenses.config', 'hr.expenses.post', match='any')
    def get_finance_settings(self, **_):
        return _dump(current_settings())

    @http.route('/api/v1/hr/expenses/finance-settings', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.config')
    def patch_finance_settings(self, **payload):
        values, revision = _values(payload)
        model, audit = request.env['liwan.hr.expense.settings'], request.env['liwan.hr.audit.event']
        before = audit._liwan_policy_snapshot(model._liwan_current())
        row = model.action_save_finance(values, revision)
        audit._liwan_log('expense_finance_changed', row, before)
        return _dump(row)
