# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.account_account import WITH_ARCHIVED, AccountUse

SETTINGS = 'liwan.hr.expense.settings'
FINANCE_FIELDS = ('journal_id', 'employee_payable_account_id', 'custody_account_id')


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
            if not (settings.employee_payable_account_id | settings.custody_account_id)._liwan_usable_by(company):
                raise ValidationError(self.env._('Every account must belong to the company.'))
            if settings.employee_payable_account_id and not settings.employee_payable_account_id.reconcile:
                raise ValidationError(self.env._('The employee payable account must allow reconciliation.'))

    @api.model
    def action_save_finance(self, vals, revision):
        """Write the accounting mapping of the current company at ``revision`` (0 = never saved); a stale one is a 409."""
        self._liwan_require_current_company('hr.expenses.config')
        row = self._liwan_current()
        moved = 'custody_account_id' in vals and vals['custody_account_id'] != (row.custody_account_id.id or False)
        if row:
            row._liwan_save(revision, vals)
        elif revision:
            raise ApiError(409, 'conflict', 'expense settings changed; reload before saving')
        else:
            row = self.create({**vals, 'company_id': self.env.company.id})
        # An issued custody sits on its issue account, which its claims and returns book to. The row is locked by now, as by every issue.
        if moved and self.env['liwan.hr.custody']._liwan_exists_in(self.env.company, ('issued',)):
            raise ApiError(409, 'custody_open', 'close the issued custody before changing the custody account')
        return row


class AccountAccount(models.Model):
    _inherit = 'account.account'

    def _liwan_account_uses(self):
        return (
            *super()._liwan_account_uses(),
            AccountUse(
                SETTINGS, ('employee_payable_account_id', 'custody_account_id'), (),
                'account_expenses', 'the account is used by the expense settings',
            ),
            AccountUse('liwan.hr.expense.category', ('account_id',), WITH_ARCHIVED, 'account_expenses', 'the account is used by an expense category'),
        )


class LiwanHrAuditEvent(models.Model):
    """The audit trail also records a change of the accounting mapping of the expense settings."""

    _inherit = 'liwan.hr.audit.event'

    # An event of this action reads as a settings change once the bridge is gone: the trail is never deleted.
    action = fields.Selection(selection_add=[('expense_finance_changed', 'Expense accounting changed')], ondelete={
        'expense_finance_changed': lambda events: events.env.cr.execute(
            "UPDATE liwan_hr_audit_event SET action = 'expense_settings_changed' WHERE id IN %s", [tuple(events.ids)]),
    })

    @api.model
    def _liwan_audited(self):
        tracked, actions = super()._liwan_audited()
        return (
            {**tracked, SETTINGS: (tracked[SETTINGS][0] + FINANCE_FIELDS, ())},
            {**actions, 'expense_finance_changed': (SETTINGS, 'hr.expenses.config')},
        )
