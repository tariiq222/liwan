# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.tools import float_compare

CLOSED_MOVE_STATES = ('done', 'cancel')


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _liwan_delivery_closed(self):
        """Whether the delivery of this line came to its end: it has moves and each is done or cancelled."""
        self.ensure_one()
        return bool(self.move_ids) and all(move.state in CLOSED_MOVE_STATES for move in self.move_ids)

    def _liwan_left_to_bill(self, as_delivered, as_ordered):
        """What is left to bill on this line, a quantity or an amount, from stock's figure and from the ordered quantity.

        Stock bills goods of the ``delivery`` policy by their delivery moves alone. Two lines cannot wait for them: one no
        delivery was ever made for while deliveries are off for its company, which is billed as ordered; and one billed
        ahead of a delivery that is still to come, which owes the customer no credit until that delivery is closed. Any
        other line keeps stock's figure, one whose delivery was cancelled included: its order is cancelled and made again.
        A line of an order billed elsewhere keeps the figure Sales gave it.
        """
        self.ensure_one()
        if self.order_id.liwan_billed_elsewhere:
            return as_delivered
        product = self.product_id
        if self.state != 'sale' or self.display_type or product.type != 'consu' or product.invoice_policy != 'delivery':
            return as_delivered
        if not self.move_ids and not self.env['liwan.inventory.settings']._liwan_delivery_pickings_enabled(self.company_id):
            return max(as_delivered, as_ordered)
        if as_delivered < 0 and not self._liwan_delivery_closed():
            return min(0.0, as_ordered)
        return as_delivered

    @api.depends('move_ids.state')
    def _compute_qty_to_invoice(self):
        super()._compute_qty_to_invoice()
        for line in self:
            line.qty_to_invoice = line._liwan_left_to_bill(line.qty_to_invoice, line.product_uom_qty - line.qty_invoiced)

    @api.depends('move_ids.state', 'price_subtotal')
    def _compute_untaxed_amount_to_invoice(self):
        super()._compute_untaxed_amount_to_invoice()
        for line in self:
            line.untaxed_amount_to_invoice = line._liwan_left_to_bill(
                line.untaxed_amount_to_invoice, line.price_subtotal - line.untaxed_amount_invoiced,
            )

    @api.depends('move_ids.state')
    def _compute_amount_to_invoice(self):
        super()._compute_amount_to_invoice()
        for line in self:
            ordered = line.product_uom_qty
            as_ordered = line.price_total * (1 - line.qty_invoiced_posted / ordered) if ordered else 0.0
            line.amount_to_invoice = line._liwan_left_to_bill(line.amount_to_invoice, as_ordered)

    def _liwan_billed_alike(self):
        """Whether this invoiced line bills the same under both policies, now and after the rest of its delivery: it is
        delivered exactly as ordered, or billed whole while its delivery is still to come (``_liwan_left_to_bill``)."""
        self.ensure_one()
        digits = self.env['decimal.precision'].precision_get('Product Unit')
        delivered = float_compare(self.qty_delivered, self.product_uom_qty, precision_digits=digits)
        billed_whole = float_compare(self.qty_invoiced, self.product_uom_qty, precision_digits=digits) >= 0
        return delivered == 0 or (billed_whole and delivered < 0 and not self._liwan_delivery_closed())
