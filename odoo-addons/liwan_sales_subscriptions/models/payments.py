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


class LiwanPaymentsService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    def _liwan_finish_one_refund(self, orders, refund):
        """Then drop the refund mark of the subscription of ``orders`` when nothing is left to give back; not while a refund of
        them still waits. It is locked first, so an hourly run never marks a refund as due while it is finished."""
        subscriptions = orders.liwan_subscription_id._liwan_lock()
        super()._liwan_finish_one_refund(orders, refund)
        if orders.transaction_ids._liwan_done_refunds().filtered('liwan_invoice_cause'):
            return
        for subscription in subscriptions:
            _cleared, error = refund[:1]._liwan_attempt(subscription._liwan_payment_given_back)
            if error:
                refund._liwan_wait(self._liwan_invoice_cause_of(error))
