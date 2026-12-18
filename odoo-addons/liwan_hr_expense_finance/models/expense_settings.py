# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.liwan_api.controllers.common import ApiError


class LiwanHrExpenseSettings(models.Model):
    """How one company's expenses are booked: the journal and the accounts the claim and the custody entries use."""

    _inherit = 'liwan.hr.expense.settings'

    journal_id = fields.Many2one('account.journal', domain="[('type', '=', 'general')]", ondelete='restrict')
    # What the company owes an employee for an out-of-pocket claim until it pays; it must allow reconciliation.
    employee_payable_account_id = fields.Many2one('account.account', ondelete='restrict')
    # What an employee holds of the company's money while a custody is open.
    custody_account_id = fields.Many2one('account.account', ondelete='restrict')

    @api.constrains('company_id', 'journal_id', 'employee_payable_account_id', 'custody_account_id')
    def _check_finance_records(self):
        for settings in self:
            company = settings.company_id
            journal = settings.journal_id
            if journal and (journal.company_id != company or (journal.currency_id and journal.currency_id != company.currency_id)):
                raise ValidationError(self.env._('The expense journal must belong to the company and use its currency.'))
            for account in settings.employee_payable_account_id | settings.custody_account_id:
                if company not in account.company_ids:
                    raise ValidationError(self.env._('Every account must belong to the company.'))
            if settings.employee_payable_account_id and not settings.employee_payable_account_id.reconcile:
                raise ValidationError(self.env._('The employee payable account must allow reconciliation.'))

    @api.model
    def action_save_finance(self, vals):
        """Write the accounting mapping of the current company, creating its row when it has none yet."""
        self._liwan_require_current_company('hr.expenses.config')
        row = self._liwan_current()
        # An issued custody sits on the account it was issued against; its claims and returns must book to that same account.
        if ('custody_account_id' in vals and vals['custody_account_id'] != (row.custody_account_id.id or False)
                and self.env['liwan.hr.custody']._liwan_exists_in(self.env.company, ('issued',))):
            raise ApiError(409, 'custody_open', 'close the issued custody before changing the custody account')
        if row:
            return row._liwan_save(row.revision, vals)
        return self.create({**vals, 'company_id': self.env.company.id})
