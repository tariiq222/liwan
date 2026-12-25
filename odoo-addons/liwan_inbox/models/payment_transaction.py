# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _liwan_after_receipt(self):
        """A paid online order of a WhatsApp cart tells the conversation once (a note, the bus and the paid notice)."""
        super()._liwan_after_receipt()
        for order in self.sale_order_ids.filtered(lambda sale_order: sale_order.state == 'sale')._liwan_inbox_orders():
            order._liwan_on_paid()
