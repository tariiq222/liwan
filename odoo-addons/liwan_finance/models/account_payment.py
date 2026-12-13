# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from odoo.addons.liwan_finance.models.posting_gate import (
    PostingRefused,
    is_period_locked,
)


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    def _liwan_posting_kind(self):
        """``gateway_payment`` for a payment an online transaction made, else ``payment``."""
        self.ensure_one()
        return self.env['account.move']._liwan_posting_kinds()['gateway_payment' if self.payment_transaction_id else 'payment']

    def action_post(self):
        """Refuse a locked date for a payment without an outstanding account: it has no entry for the gate of
        ``account.move._post`` to see, and Odoo would post it without a word."""
        for payment in self.filtered(lambda pay: not pay.outstanding_account_id and not pay._liwan_posting_kind().system):
            if is_period_locked(payment.date, payment.journal_id, company=payment.company_id):
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=payment.date), 'period_locked', 'date',
                )
        return super().action_post()
