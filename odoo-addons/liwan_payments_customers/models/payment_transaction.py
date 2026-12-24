# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _create_payment(self, **extra_create_values):
        """Book the payment of a refund on the customer the payment it gives back was booked on.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9): a refund copies the payer of its
        source, and stock books it on the payer's present company (account_payment/models/payment_transaction.py:154).
        Once the payer left its customer, the refund would be a debt of the new one and the former one would keep a credit.
        A refund whose source has no recorded payment is stock's. Remove it when stock or ``liwan_payments`` books it there:
        ``test_canary_stock_still_books_the_present_customer`` fails then.
        """
        given_back = self.source_transaction_id.payment_id
        if self.operation == 'refund' and given_back:
            extra_create_values = {'partner_id': given_back.partner_id.id, **extra_create_values}
        return super()._create_payment(**extra_create_values)
