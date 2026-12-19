# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Goods invoiced as delivered keep one bill when stock cannot answer: Inventory left the plan, or the bill came first."""
from odoo.tests import tagged

from .finance_common import FinanceDeliveryCase
from odoo.addons.liwan_sales_finance.tests.test_credit_limit import (
    _set_company_credit_mode,
)


@tagged('post_install', '-at_install', 'liwan')
class TestBillingWithoutStock(FinanceDeliveryCase):

    def setUp(self):
        super().setUp()
        self.set_delivery('picking', 'delivered')
        self.goods.invoice_policy = 'delivery'

    def inventory(self, included):
        self.feature('inventory.enabled', included)

    def sale_after_the_loss(self, **values):
        self.inventory(False)
        order = self.sale(**values)
        self.assertFalse(order.picking_ids)
        return order

    def billed_ahead(self):
        """An order of 10 billed whole while Inventory was out of the plan, its delivery made once Inventory is back."""
        order = self.sale_after_the_loss()
        invoice = self.bill(order)
        self.post_invoice(invoice.id)
        self.inventory(True)
        order._liwan_deliver(self.biller)
        self.assertEqual(len(order.picking_ids), 1)
        return order

    def to_invoice(self, order):
        """The stored quantity, after the same figure computed afresh."""
        line = order.order_line.filtered('product_id')
        line.invalidate_recordset()
        stored = line.qty_to_invoice
        line._compute_qty_to_invoice()
        self.assertEqual(line.qty_to_invoice, stored)
        return stored

    def test_an_order_confirmed_after_the_loss_bills_the_ordered_quantity_once(self):
        order = self.sale_after_the_loss()
        self.assertEqual((self.to_invoice(order), order.invoice_status), (10.0, 'to invoice'))
        invoice = self.bill(order)
        self.assertEqual((invoice.state, invoice.amount_total), ('draft', 100.0))
        # The draft holds the quantity already.
        self.assertEqual(self.to_invoice(order), 0.0)
        self.assertEqual(self.invoice_order(self.biller, order, expect=422)['code'], 'nothing_to_invoice')
        self.post_invoice(invoice.id)
        self.assertEqual(self.to_invoice(order), 0.0)
        self.assertEqual(self.invoice_order(self.biller, order, expect=422)['code'], 'nothing_to_invoice')

    def test_a_cancelled_draft_gives_the_quantity_back(self):
        order = self.sale_after_the_loss()
        self.bill(order).button_cancel()
        self.assertEqual(self.to_invoice(order), 10.0)

    def test_a_delivery_made_after_the_bill_bills_nothing_more(self):
        order = self.billed_ahead()
        self.assertEqual(self.to_invoice(order), 0.0)
        self.deliver_quantity(order, 4.0)
        self.assertEqual((order.order_line.qty_delivered, self.to_invoice(order)), (4.0, 0.0))
        self.assertEqual(self.invoice_order(self.biller, order, expect=422)['code'], 'nothing_to_invoice')
        self.deliver_quantity(order, 6.0)
        self.assertEqual((order.order_line.qty_delivered, self.to_invoice(order)), (10.0, 0.0))
        self.assertEqual(order.invoice_status, 'invoiced')

    def test_a_delivery_closed_short_leaves_the_undelivered_quantity_to_credit(self):
        order = self.billed_ahead()
        self.deliver_quantity(order, 4.0, close=True)
        self.assertEqual(self.to_invoice(order), -6.0)
        self.assertEqual((order.order_line.amount_to_invoice, order.order_line.untaxed_amount_to_invoice), (-60.0, -60.0))

    def test_an_order_whose_delivery_was_open_at_the_loss_stays_billed_as_delivered(self):
        order = self.sale()
        self.inventory(False)
        self.assertEqual(self.to_invoice(order), 0.0)
        self.deliver_quantity(order, 4.0)
        self.assertEqual(self.to_invoice(order), 4.0)

    def test_the_credit_exposure_counts_the_order_once(self):
        _set_company_credit_mode(self.env, self.fin, 'warn', default_limit=1000.0)
        order = self.sale_after_the_loss()
        partner = order.partner_id

        def exposure():
            self.env.invalidate_all()
            return partner.credit, partner.credit_to_invoice

        self.assertEqual(exposure(), (0.0, 100.0))
        invoice = self.bill(order)
        self.assertEqual(exposure(), (0.0, 100.0))
        self.post_invoice(invoice.id)
        self.assertEqual(exposure(), (100.0, 0.0))
        self.inventory(True)
        order._liwan_deliver(self.biller)
        self.deliver_quantity(order, 4.0)
        self.assertEqual(exposure(), (100.0, 0.0))
        self.assertEqual((order.order_line.amount_to_invoice, order.order_line.untaxed_amount_to_invoice), (0.0, 0.0))

    def test_goods_invoiced_as_ordered_are_left_to_stock(self):
        self.goods.invoice_policy = 'order'
        order = self.sale_after_the_loss()
        self.assertEqual(self.to_invoice(order), 10.0)
        self.post_invoice(self.bill(order).id)
        self.assertEqual(self.to_invoice(order), 0.0)


@tagged('post_install', '-at_install', 'liwan')
class TestPolicyChangeKeepsTheBill(FinanceDeliveryCase):
    """A policy change the guard allows leaves what a confirmed order bills as it was, whatever is delivered later."""

    def setUp(self):
        super().setUp()
        self.set_delivery('picking', 'ordered')
        self.goods.invoice_policy = 'order'
        self.template = self.goods.product_tmpl_id

    def test_goods_billed_as_ordered_are_not_credited_by_a_partial_delivery(self):
        order = self.sale()
        self.post_invoice(self.bill(order).id)
        self.template._liwan_store_invoice_policy('delivery')
        self.deliver_quantity(order, 4.0)
        self.assertEqual((order.order_line.qty_delivered, order.order_line.qty_to_invoice), (4.0, 0.0))
        self.assertEqual(self.invoice_order(self.biller, order, expect=422)['code'], 'nothing_to_invoice')
        self.deliver_quantity(order, 6.0)
        self.assertEqual(order.order_line.qty_to_invoice, 0.0)

    def test_a_draft_invoice_holds_the_policy_of_a_delivery_closed_short(self):
        order = self.sale()
        self.assertEqual(self.bill(order).state, 'draft')
        self.assertFalse(self.template._liwan_count_billing_lines())
        self.deliver_quantity(order, 4.0, close=True)
        self.assertEqual(self.template._liwan_count_billing_lines(), 1)
