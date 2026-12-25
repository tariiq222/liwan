# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .sale_order import QUOTATION_STATES, ConfirmationHeld

ORDER_HELD = 'order_held'


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    liwan_invoice_cause = fields.Selection(
        selection_add=[(ORDER_HELD, "The order is held")], ondelete={ORDER_HELD: 'set pending'},
    )

    def _liwan_staff_order(self):
        """The staff quotation or order this payment is for, or an empty recordset: every other order is stock's."""
        orders = self.sale_order_ids
        return orders if len(orders) == 1 and orders.liwan_staff_document else orders.browse()

    def _liwan_confirm_paid_order(self):
        """Confirm a staff quotation through the Sales path instead of stock's.

        Stock confirms any quotation that reached its prepayment, whatever its validity or state. A staff quotation goes
        through ``sale.order._liwan_confirm_received``, which keeps the gates a staff confirm has and leaves a payment
        that came too late recorded on the order. Calling it again for the same payment confirms nothing twice.
        """
        order = self._liwan_staff_order()
        return order._liwan_confirm_received(self) if order else super()._liwan_confirm_paid_order()

    def _liwan_mail_confirmation(self, orders):
        order = self._liwan_staff_order()
        if order:
            order._liwan_mail_confirmed()
        else:
            super()._liwan_mail_confirmation(orders)

    def _liwan_after_receipt(self):
        """The payment a quotation asked for is the customer's acceptance, also when its confirmation was refused: the refusal
        undid the record of it."""
        super()._liwan_after_receipt()
        order = self._liwan_staff_order()
        if order.state in QUOTATION_STATES and order._liwan_reached() and not order._liwan_held_reason():
            order._liwan_record_payment_answer()

    def _liwan_make_order_invoices(self):
        """Bill a staff order once, through the Sales billing plan instead of stock's automatic invoicing.

        Stock invoices what it finds: a down payment for a partly paid order and a final invoice for a paid one, so a
        settlement that arrives after the invoice was posted bills the order a second time. A staff order follows
        ``liwan.sales.billing``, which settles the posted receivables first and makes at most the one invoice the order
        still earns. With automatic invoicing off this hook is not reached and no invoice is made.
        """
        if not self._liwan_staff_order():
            super()._liwan_make_order_invoices()
            return
        known = self.invoice_ids
        self.env['liwan.sales.billing']._liwan_settle(self)
        self._liwan_post_made_invoices(known)

    def _liwan_make_due_invoice(self):
        """The billing plan decides what a staff order bills late, as it does when the payment arrives. This payment exists
        already, so the posted invoices it settles are matched here. A draft may be the late bill itself, so nothing is made
        beside one."""
        order = self._liwan_staff_order()
        if order:
            if not order._liwan_draft_invoices():
                self._liwan_make_order_invoices()
                self._liwan_match_open_invoices()
        else:
            super()._liwan_make_due_invoice()


class LiwanPaymentsService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_invoice_cause_of(self, error, default='other'):
        return ORDER_HELD if isinstance(error, ConfirmationHeld) else super()._liwan_invoice_cause_of(error, default)

    @api.model
    def _liwan_causes_outliving_cancel(self):
        return (*super()._liwan_causes_outliving_cancel(), ORDER_HELD)
