# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import AccessError

from .posting import can, finance_view, payment_values, require_payment_journal
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models import approval_control as control
from odoo.addons.liwan_finance.models.posting_gate import is_period_locked
from odoo.addons.liwan_finance.models.posting_source import (
    draft_ref,
    lock_source,
    stage_or_post,
)


class LiwanHrExpenseClaim(models.Model):
    """The accounting side of a claim: the states after approval and the entry and payment that book it."""

    _inherit = 'liwan.hr.expense.claim'

    state = fields.Selection(
        selection_add=[('posted', 'Posted'), ('paid', 'Paid')],
        ondelete={'posted': lambda claims: claims.write({'state': 'approved'}), 'paid': lambda claims: claims.write({'state': 'approved'})},
    )
    liwan_move_id = fields.Many2one(
        'account.move', string='Journal entry', copy=False, readonly=True, index='btree_not_null', ondelete='restrict',
    )
    liwan_payment_id = fields.Many2one(
        'account.payment', string='Payment', copy=False, readonly=True, index='btree_not_null', ondelete='restrict',
    )

    def _liwan_posting_lines(self):
        """``(journal, lines)`` of the entry: a debit per line on its category account, one credit to the payable or custody
        account. The credit carries ``employee_id`` for the preview only."""
        self.ensure_one()
        settings = self.env['liwan.hr.expense.settings'].with_company(self.company_id)._liwan_current()
        credit = settings.custody_account_id if self.funding == 'custody' else settings.employee_payable_account_id
        unmapped = self.line_ids.category_id.filtered(lambda category: not category.account_id)
        if not (settings.journal_id and credit) or unmapped:
            raise ApiError(
                422, 'settings_incomplete', 'the expense accounts are not all set', field='accounts',
                details={'journal': bool(settings.journal_id), 'credit_account': bool(credit), 'categories': unmapped.ids},
            )
        analytic_on = self.env['liwan.finance.settings']._liwan_module_enabled('analytic', self.company_id)
        lines = [{
            'account_id': line.category_id.account_id.id, 'name': line.description, 'debit': line.amount, 'credit': 0.0,
            **({'analytic_distribution': {str(line.category_id.analytic_account_id.id): 100}}
               if analytic_on and line.category_id.analytic_account_id else {}),
        } for line in self.line_ids]
        contact = self.employee_id.work_contact_id
        lines.append({
            'account_id': credit.id, 'name': self.name, 'debit': 0.0, 'employee_id': self.employee_id.id,
            'credit': self.company_id.currency_id.round(sum(self.line_ids.mapped('amount'))),
            **({'partner_id': contact.id} if contact else {}),
        })
        return settings.journal_id, lines

    def _liwan_preview(self):
        """``(journal, lines, warnings)`` of the entry; a locked period is a warning, anything else posting refuses is refused."""
        journal, lines = self._liwan_posting_lines()
        warnings = [{'code': 'period_locked'}] if is_period_locked(self.date, journal, company=self.company_id) else []
        return journal, lines, warnings

    def _liwan_require_other_than_claimant(self):
        """The claimant never books or pays their own claim, whatever else they hold."""
        if self.employee_user_id == self.env.user:
            raise AccessError(self.env._('Another user books and pays a claim.'))

    def action_post(self, revision):
        """Post the entry of the approved claim; the claim becomes ``posted``. Under a finance approval the entry stays a
        draft and the claim approved: the same call resumes once it is approved. A custody claim is checked against its custody's lock."""
        self._liwan_require_other_than_claimant()
        lock_source(self)
        claim = self._liwan_begin(revision, 'approved')
        custody = claim.custody_id
        if custody:
            control.lock(custody)
            if custody.state != 'issued' or claim.currency_id.compare_amounts(claim.total, custody.balance) > 0:
                raise ApiError(422, 'custody_insufficient', 'the custody does not hold the amount of this claim', field='custody_id')
        journal, lines = claim._liwan_posting_lines()
        entry = [{key: value for key, value in line.items() if key != 'employee_id'} for line in lines]
        move = stage_or_post(claim, 'expense_receipt', journal, claim.date, {'ref': claim.name}, lines=entry)
        if move.state == 'posted':
            claim._liwan_save(revision, {'state': 'posted', 'liwan_move_id': move.id})
        return move

    def action_pay(self, revision, journal, day):
        """Pay the out-of-pocket claim from ``journal`` on ``day``; the claim becomes ``paid``."""
        self._liwan_require_other_than_claimant()
        lock_source(self)
        claim = self._liwan_begin(revision, 'posted')
        company = claim.company_id
        require_payment_journal(journal, company)
        move = claim.liwan_move_id
        owed = move.line_ids.filtered(lambda line: line.credit > 0)
        payable = owed.account_id
        if (claim.funding != 'out_of_pocket' or move.state != 'posted' or move.liwan_expense_claim_id != claim
                or move.liwan_expense_origin != 'receipt' or len(owed) != 1 or not payable.reconcile):
            raise ApiError(422, 'invalid', 'the claim has no payable entry to pay', field='state')
        if day < move.date:
            raise ApiError(422, 'invalid', 'the payment date is before the claim entry', field='date')
        amount = company.currency_id.round(-owed.amount_residual)
        if amount <= 0:
            raise ApiError(422, 'invalid', 'the claim owes nothing', field='state')
        payment = stage_or_post(
            claim, 'expense_payment', journal, day, payment_values(claim.employee_id, amount, claim.name, payable, outbound=True),
            facts=[(owed.id, owed.amount_residual)],
        )
        if payment.state == 'draft':
            return payment
        (owed | payment.move_id.line_ids.filtered(lambda line: line.account_id == payable and line.debit > 0)).reconcile()
        if not owed.reconciled:
            raise ApiError(422, 'invalid', 'the claim was not fully paid', field='state')
        claim._liwan_save(revision, {'state': 'paid', 'liwan_payment_id': payment.id})
        return payment

    def _liwan_allowed_actions(self):
        actions = super()._liwan_allowed_actions()
        poster = self._liwan_can('hr.expenses.post', self.company_id) and self.employee_user_id != self.env.user
        if poster and self.state == 'approved' and can(self.env, 'finance.entries.post', self.company_id):
            actions.append('post')
        if poster and self.state == 'posted' and self.funding == 'out_of_pocket' and can(self.env, 'finance.payments.post', self.company_id):
            actions.append('pay')
        return actions

    def _liwan_finance_view(self):
        drafts = {}
        if self.state == 'approved' and can(self.env, 'finance.entries.read', self.company_id):
            drafts = draft_ref(self, 'expense_receipt', 'draft_entry_id')
        elif self.state == 'posted' and can(self.env, 'finance.payments.read', self.company_id):
            drafts = draft_ref(self, 'expense_payment', 'draft_payment_id')
        return finance_view(self, self.liwan_move_id, self.liwan_payment_id, drafts)
