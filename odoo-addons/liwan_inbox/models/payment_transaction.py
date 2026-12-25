# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _liwan_after_receipt(self, confirmed):
        """An online order of a WhatsApp cart that this payment confirmed tells the conversation (a note, the bus and the
        paid notice)."""
        super()._liwan_after_receipt(confirmed)
        for order in confirmed._liwan_inbox_orders():
            order._liwan_on_paid()
