# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    # The subscription this payment prepays: money received on the quotation that opened it.
    liwan_subscription_id = fields.Many2one('liwan.subscription', 'Prepaid subscription', readonly=True, copy=False, index='btree_not_null')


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
        for subscription in subscriptions:
            # Seal authority outside the retryable follow-up: a refused listener must never permit late confirmation.
            subscription._liwan_founding_financial_fact()
        super()._liwan_finish_one_refund(orders, refund)
        if orders.transaction_ids._liwan_done_refunds().filtered('liwan_invoice_cause'):
            return
        for subscription in subscriptions:
            _cleared, error = refund[:1]._liwan_attempt(subscription._liwan_payment_given_back)
            if error:
                refund._liwan_wait(self._liwan_invoice_cause_of(error))
                return
