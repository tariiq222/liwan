# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    # The subscription this payment prepays: money received on the quotation that opened it.
    liwan_subscription_id = fields.Many2one('liwan.subscription', 'Prepaid subscription', readonly=True, copy=False, index='btree_not_null')

    def _liwan_open_receivables(self):
        """The posted receivable lines of these payments that nothing has settled in full yet."""
        return self.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable' and line.parent_state == 'posted' and not line.reconciled,
        )


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _post_process(self):
        """Hand the payment stock just recorded to the subscription its order opened: the order is confirmed before stock
        creates the payment, so the opening itself found none."""
        super()._post_process()
        for order in self.filtered(lambda tx: tx.state == 'done').sale_order_ids:
            order._liwan_prepay_subscription()

    def _liwan_settle_own_refunds(self):
        """Reconcile what was given back of this payment before the confirmation with it, so only the money kept prepays."""
        self.ensure_one()
        refunds = self.child_transaction_ids.filtered(lambda tx: tx.operation == 'refund' and tx.state == 'done')
        if refunds.payment_id:
            (self | refunds).payment_id._liwan_open_receivables().reconcile()
