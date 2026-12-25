# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _create_payment(self, **extra_create_values):
        """Book the payment of a refund on the customer whose receivable the payment it gives back is on.

        A local workaround over stock Odoo (docs/odoo-update-assessment.md, section 9): a refund copies the payer of its
        source, and stock books it on the payer's present company (account_payment/models/payment_transaction.py:154).
        Once the payer left its customer, the refund would be a debt of the new one and the former one would keep a credit.
        The receivable item decides: stock re-books it, not the payment, when a customer becomes a contact of another one
        (account/models/partner.py:772). A payment without an entry falls back to its customer's present company. A refund
        whose source has no recorded payment is stock's. Remove it when stock or ``liwan_payments`` books it there:
        ``test_canary_stock_still_books_the_present_customer`` fails then.
        """
        given_back = self.source_transaction_id.payment_id
        if self.operation == 'refund' and given_back:
            receivable = given_back.move_id.line_ids.filtered(lambda item: item.account_id.account_type == 'asset_receivable')
            customer = receivable.partner_id[:1] or given_back.partner_id.commercial_partner_id
            extra_create_values = {'partner_id': customer.id, **extra_create_values}
        return super()._create_payment(**extra_create_values)
