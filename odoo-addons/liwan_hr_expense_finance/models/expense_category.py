# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.liwan_api.serializers.common import ref


class LiwanHrExpenseCategory(models.Model):
    """The accounts a category books to: the expense account of its lines and, optionally, their cost center."""

    _inherit = 'liwan.hr.expense.category'

    account_id = fields.Many2one('account.account', ondelete='restrict')
    analytic_account_id = fields.Many2one('account.analytic.account', ondelete='restrict')

    @api.constrains('company_id', 'account_id', 'analytic_account_id')
    def _check_finance_records(self):
        for category in self:
            company = category.company_id
            if not category.account_id._liwan_usable_by(company):
                raise ValidationError(self.env._('The expense account must belong to the company.'))
            if category.analytic_account_id.company_id and category.analytic_account_id.company_id != company:
                raise ValidationError(self.env._('The cost center must belong to the company.'))

    @api.constrains('account_id')
    def _check_account_active(self):
        """Checked when the account is chosen only: a category that already names an archived one keeps its other fields editable."""
        if any(category.account_id and not category.account_id.active for category in self):
            raise ValidationError(self.env._('The expense account is archived.'))

    def _liwan_finance_view(self):
        """The accounts of this category for those who configure or book expenses; the others see none."""
        company = self.company_id
        if not (self._liwan_can('hr.expenses.config', company) or self._liwan_can('hr.expenses.post', company)):
            return None
        return {'account': ref(self.account_id), 'analytic_account': ref(self.analytic_account_id)}
