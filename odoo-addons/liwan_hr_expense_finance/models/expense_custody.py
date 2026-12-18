# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError

from .posting import can, finance_view, payment_values, require_payment_journal
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.posting_source import (
    draft_ref,
    lock_source,
    stage_or_post,
)
from odoo.addons.liwan_hr.models.expense_constants import WRITE_CONTEXT, WRITE_TOKEN


class LiwanHrCustody(models.Model):
    """The accounting side of a custody: it is issued by an outbound payment, takes money back and closes at zero."""

    _inherit = 'liwan.hr.custody'

    state = fields.Selection(
        selection_add=[('issued', 'Issued'), ('closed', 'Closed')], ondelete={'issued': 'set default', 'closed': 'set default'},
    )
    liwan_payment_id = fields.Many2one(
        'account.payment', string='Issue payment', copy=False, readonly=True, index='btree_not_null', ondelete='restrict',
    )
    # Existence only: a custody manager may not read payments, yet a draft payment waiting for finance stops the cancel.
    liwan_payment_pending = fields.Boolean(compute='_compute_payment_pending', compute_sudo=True)

    def _liwan_require_other_than_holder(self):
        """The employee who holds a custody never issues, takes back or closes it, whatever else they hold."""
        if self.employee_user_id == self.env.user:
            raise AccessError(self.env._('Another user issues, takes back and closes a custody.'))

    def _liwan_book(self, revision, vals):
        return self.with_context(**{WRITE_CONTEXT: WRITE_TOKEN})._liwan_save(revision, vals)

    def _liwan_begin_booking(self, revision, state):
        """Lock the custody and the policies, require the revision read and ``state`` (else 409) and custody on; its account."""
        lock_source(self)
        self.invalidate_recordset()
        if revision != self.revision or self.state != state:
            raise ApiError(409, 'conflict', 'the custody changed; reload before saving')
        self.with_company(self.company_id)._liwan_require_on()
        settings = self.env['liwan.hr.expense.settings'].with_company(self.company_id)._liwan_current()
        if not settings.custody_account_id:
            raise ApiError(
                422, 'settings_incomplete', 'the custody account is not set', field='accounts', details={'credit_account': False},
            )
        return settings.custody_account_id

    def action_issue(self, revision, journal, day):
        """Hand the drafted custody to the employee: an outbound payment from ``journal`` to the custody account."""
        self._liwan_require_other_than_holder()
        account = self._liwan_begin_booking(revision, 'draft')
        require_payment_journal(journal, self.company_id)
        self._liwan_check_limit(self.employee_id, self.amount, exclude=self)
        payment = stage_or_post(
            self, 'custody_issue', journal, day, payment_values(self.employee_id, self.amount, self.name, account, outbound=True),
        )
        if payment.state != 'draft':
            self._liwan_book(revision, {'state': 'issued', 'issued_at': fields.Datetime.now(), 'liwan_payment_id': payment.id})
        return payment

    def action_return(self, revision, journal, day, amount, note=None):
        """Take ``amount`` back from the employee: an inbound payment into ``journal`` against the custody account."""
        self._liwan_require_other_than_holder()
        account = self._liwan_begin_booking(revision, 'issued')
        currency = self.currency_id
        require_payment_journal(journal, self.company_id)
        amount = currency.round(amount)
        if amount <= 0 or currency.compare_amounts(amount, self.balance) > 0:
            raise ApiError(422, 'custody_insufficient', 'the employee does not hold that amount', field='amount')
        values = {'custody_id': self.id, 'date': day, 'amount': amount, 'note': note or False}
        returns = self.env['liwan.hr.custody.return'].with_context(**{WRITE_CONTEXT: WRITE_TOKEN})
        # A return waiting for finance is rebuilt, not doubled.
        entry = self.return_ids.filtered(lambda row: row.state == 'draft')
        if entry:
            entry.with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).write(values)
        else:
            entry = returns.create(values)
        lock_source(entry)
        payment = stage_or_post(
            entry, 'custody_return', journal, day, payment_values(self.employee_id, amount, self.name, account, outbound=False),
        )
        if payment.state != 'draft':
            entry.with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).write({'state': 'posted', 'liwan_payment_id': payment.id})
            self._liwan_book(revision, {})
        return payment

    def action_close(self, revision):
        """Close the custody once the employee holds nothing of it."""
        self._liwan_require_other_than_holder()
        self._liwan_begin_booking(revision, 'issued')
        if self.currency_id.compare_amounts(self.balance, 0):
            raise ApiError(422, 'invalid', 'the custody still holds a balance', field='balance')
        if self.return_ids.filtered(lambda row: row.state == 'draft'):
            raise ApiError(422, 'invalid', 'a custody return is waiting for finance', field='state')
        return self._liwan_book(revision, {'state': 'closed'})

    @api.depends_context('uid')
    def _compute_payment_pending(self):
        for custody in self:
            custody.liwan_payment_pending = bool(
                self.env['account.payment'].search_count([('liwan_custody_id', '=', custody.id), ('state', '=', 'draft')], limit=1),
            )

    def _liwan_has_pending_payment(self):
        self.invalidate_recordset(['liwan_payment_pending'])
        return self.liwan_payment_pending

    def _liwan_allowed_actions(self):
        actions = super()._liwan_allowed_actions()
        if not self._liwan_can('hr.custody.manage', self.company_id) or self.employee_user_id == self.env.user:
            return actions
        if self.state == 'draft' and can(self.env, 'finance.payments.post', self.company_id):
            actions.append('issue')
        if self.state == 'issued':
            if self.currency_id.compare_amounts(self.balance, 0) > 0 and can(self.env, 'finance.payments.post', self.company_id):
                actions.append('return')
            if not self.currency_id.compare_amounts(self.balance, 0):
                actions.append('close')
        return actions

    def _liwan_finance_view(self):
        drafts = draft_ref(self, 'custody_issue', 'draft_payment_id') if self.state == 'draft' and can(
            self.env, 'finance.payments.read', self.company_id) else {}
        return finance_view(self, self.env['account.move'], self.liwan_payment_id, drafts)


class LiwanHrCustodyReturn(models.Model):
    """The accounting side of a custody return: the inbound payment that books the money coming back."""

    _inherit = 'liwan.hr.custody.return'

    state = fields.Selection(selection_add=[('posted', 'Posted')], ondelete={'posted': 'set default'})
    liwan_payment_id = fields.Many2one(
        'account.payment', string='Payment', copy=False, readonly=True, index='btree_not_null', ondelete='restrict',
    )

    def _liwan_finance_view(self):
        return finance_view(self, self.env['account.move'], self.liwan_payment_id, {})
