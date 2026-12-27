# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Goods of an order that Sales says is billed elsewhere keep the figure of Sales, whatever stock can answer."""
from odoo.tests import tagged

from .common import InventorySalesCase


@tagged('post_install', '-at_install', 'liwan')
class TestBilledElsewhere(InventorySalesCase):

    def figures(self, order):
        """What is left to invoice on the one line of ``order``: a quantity and two amounts, stored and computed afresh alike."""
        self.env.flush_all()
        self.env.invalidate_all()
        line = order.order_line
        stored = (line.qty_to_invoice, line.untaxed_amount_to_invoice, line.amount_to_invoice)
        line._compute_qty_to_invoice()
        line._compute_untaxed_amount_to_invoice()
        line._compute_amount_to_invoice()
        self.assertEqual((line.qty_to_invoice, line.untaxed_amount_to_invoice, line.amount_to_invoice), stored)
        return stored

    def test_goods_no_delivery_was_made_for_are_billed_as_ordered_unless_the_order_is_billed_elsewhere(self):
        self.set_delivery('none')
        self.goods.taxes_id = False
        self.goods.invoice_policy = 'delivery'
        ordinary = self.goods_order()
        self.assertFalse(ordinary.order_line.move_ids)
        self.assertEqual(self.figures(ordinary), (2.0, 20.0, 20.0))

        def elsewhere(orders):
            orders.liwan_billed_elsewhere = True

        self.patch(type(self.env['sale.order']), '_compute_liwan_billed_elsewhere', elsewhere)
        marked = self.goods_order()
        self.assertFalse(marked.order_line.move_ids)
        self.assertEqual((self.figures(marked), marked.invoice_status), ((0.0, 0.0, 0.0), 'no'))
