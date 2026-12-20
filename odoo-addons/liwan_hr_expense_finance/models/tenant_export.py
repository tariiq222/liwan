# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanHrExpenseFinanceTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_expense_export_columns(self):
        """The accounting mapping and the links to entries and payments, as columns of the expense datasets (Finance's data: only while Finance is readable)."""
        columns = super()._liwan_expense_export_columns()
        return {
            **columns,
            'liwan.hr.expense.category': ('account_id', 'analytic_account_id'),
            'liwan.hr.expense.settings': ('journal_id', 'employee_payable_account_id', 'custody_account_id'),
            'liwan.hr.expense.claim': ('liwan_move_id', 'liwan_payment_id'),
            'liwan.hr.custody': ('liwan_payment_id',),
            'liwan.hr.custody.return': ('liwan_payment_id',),
        } if self._liwan_export_features().get('finance.enabled') else columns
