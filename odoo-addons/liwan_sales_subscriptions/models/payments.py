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

    def _liwan_kept_by_invoice(self, invoice_id):
        """What the invoice numbered ``invoice_id`` took of these payments, less what was paid out on its credit notes. The
        number is only compared with the documents these payments settled, so one that names no such invoice keeps nothing."""
        taken = self.move_id.line_ids.matched_debit_ids.filtered(lambda partial: partial.debit_move_id.move_id.id == invoice_id)
        credited = taken.debit_move_id.move_id.reversal_move_ids.line_ids.matched_debit_ids
        returned = credited.filtered(lambda partial: partial.debit_move_id.payment_id.payment_type == 'outbound')
        return sum(taken.mapped('amount')) - sum(returned.mapped('amount'))


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _post_process(self):
        """Hand the payment stock just recorded to the subscription its order opened (the order is confirmed before stock
        creates the payment, so the opening itself found none), and settle a refund with the prepayment it gives back."""
        super()._post_process()
        done = self.filtered(lambda tx: tx.state == 'done')
        for order in done.sale_order_ids:
            order._liwan_prepay_subscription()
        for prepayment in done.source_transaction_id.filtered('payment_id.liwan_subscription_id'):
            # Locked first, so an hourly run never marks a refund as due while it is recorded.
            subscription = prepayment.payment_id.liwan_subscription_id._liwan_lock()
            prepayment._liwan_settle_own_refunds()
            # Only a mark is cleared here: clearing would also stop the clock of an ended subscription that has none yet, and
            # its 72 hours would never end with the notice that nothing is left to refund.
            if subscription.refund_due_at:
                subscription._liwan_clear_refund_mark()

    def _liwan_settle_own_refunds(self):
        """Reconcile what was given back of this payment with it, so only the money kept prepays."""
        self.ensure_one()
        refunds = self.child_transaction_ids.filtered(lambda tx: tx.operation == 'refund' and tx.state == 'done')
        if refunds.payment_id:
            (self | refunds).payment_id._liwan_open_receivables().reconcile()
