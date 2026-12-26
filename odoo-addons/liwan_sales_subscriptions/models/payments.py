# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    # The subscription this payment prepays: money received on the quotation that opened it.
    liwan_subscription_id = fields.Many2one('liwan.subscription', 'Prepaid subscription', readonly=True, copy=False, index='btree_not_null')

    def _liwan_invoices_keeping_money(self):
        """What took money of these payments and gave back less than that on its own credit notes, by a payment or a bank
        statement line: the invoices they settled."""
        keeping = self.env['account.move']
        settled = self.move_id.line_ids.matched_debit_ids.grouped(lambda partial: partial.debit_move_id.move_id)
        for invoice, taken in settled.items():
            credited = invoice.reversal_move_ids.line_ids.matched_debit_ids
            returned = credited.filtered(lambda part: part.debit_move_id.statement_line_id or part.debit_move_id.payment_id.payment_type == 'outbound')
            if invoice.company_currency_id.compare_amounts(sum(taken.mapped('amount')), sum(returned.mapped('amount'))) > 0:
                keeping |= invoice
        return keeping


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _liwan_after_receipt(self):
        """Hand the payment to its order's subscription: the confirmation came before the payment, so its opening found none."""
        super()._liwan_after_receipt()
        for order in self.sale_order_ids:
            order._liwan_prepay_subscription()

    def _post_process(self):
        """Settle a refund with the prepayment it gives back."""
        super()._post_process()
        for prepayment in self.filtered(lambda tx: tx.state == 'done').source_transaction_id.filtered('payment_id.liwan_subscription_id'):
            # Locked first, so an hourly run never marks a refund as due while it is recorded.
            subscription = prepayment.payment_id.liwan_subscription_id._liwan_lock()
            prepayment._liwan_reconcile_own_refunds()
            subscription._liwan_payment_given_back()

    def _liwan_reconcile_own_refunds(self):
        """Then with the other money the subscription holds: Sales records a refund on the newest payment, whose money an
        invoice may have taken. So only the money kept prepays."""
        super()._liwan_reconcile_own_refunds()
        for tx in self.filtered('sale_order_ids.liwan_subscription_id'):
            refunds = tx._liwan_done_refunds().payment_id
            if refunds._liwan_open_receivables():
                others = tx.payment_id.liwan_subscription_id._liwan_with_fresh_prepayment().liwan_prepayment_line_ids.payment_id
                (others | refunds)._liwan_open_receivables().reconcile()
