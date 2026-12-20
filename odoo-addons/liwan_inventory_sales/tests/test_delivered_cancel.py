# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An order whose goods left is not cancelled by any path: staff, the payments service or a cart of the Inbox."""
from unittest import SkipTest

from odoo.modules.registry import Registry
from odoo.tests import tagged
from odoo.tests.common import get_db_name

from .common import InventorySalesCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inbox.tests.test_orders import OrderCase, cart_line
from odoo.addons.liwan_inventory.tests.stock_support import put_stock, validate


@tagged('post_install', '-at_install', 'liwan')
class TestDeliveredCancel(InventorySalesCase):

    def setUp(self):
        super().setUp()
        self.set_delivery('picking')

    def assertCancelRefused(self, call):
        with self.assertRaises(LiwanAccessRule) as caught, self.env.cr.savepoint():
            call()
        self.assertEqual((caught.exception.code, caught.exception.status), ('transition_forbidden', 403))
        self.env.invalidate_all()

    def test_no_path_cancels_an_order_with_a_done_delivery(self):
        delivered, waiting = self.goods_order(), self.goods_order()
        self.deliver(delivered.picking_ids)
        payments = self.env['liwan.payments.service']
        for name, call in {
            'stock': delivered.action_cancel,
            'stock, unguarded': delivered._action_cancel,
            'payments': lambda: payments._liwan_request_cancel(delivered),
            'a customer': lambda: payments._liwan_request_cancel(delivered, requested_by_customer=True),
            'a batch': lambda: payments._liwan_request_cancel(waiting | delivered),
        }.items():
            with self.subTest(path=name):
                self.assertCancelRefused(call)
                self.assertEqual((delivered.state, waiting.state), ('sale', 'sale'))
                self.assertNotEqual(waiting.picking_ids.state, 'cancel')

    def test_the_open_rest_of_a_part_delivered_order_survives_the_refusal(self):
        order = self.goods_order()
        picking = order.picking_ids
        put_stock(self.env, self.goods, picking.location_id, 1)
        picking.action_assign()
        picking.move_ids.write({'quantity': 1, 'picked': True})
        validate(picking)
        rest = order.picking_ids - picking
        self.assertTrue(rest)
        self.assertCancelRefused(order._action_cancel)
        self.assertNotIn(rest.state, ('done', 'cancel'))

    def test_a_seller_without_any_inventory_right_is_refused_too(self):
        seller = self._member('is_plain_seller', self.company, 'liwan_sales.role_sales_agent')
        order = self.make_order(seller, self.company, lines=[self.goods_line()])
        order.action_confirm()
        self.deliver(order.picking_ids)
        self.env.invalidate_all()
        self.assertFalse(order.with_user(seller)._liwan_actions(seller)['cancel'])
        self.assertCancelRefused(order.with_user(seller)._action_cancel)

    def test_an_order_still_waiting_for_its_delivery_is_cancelled(self):
        order = self.goods_order()
        self.env['liwan.payments.service']._liwan_request_cancel(order)
        self.assertEqual((order.state, order.picking_ids.state), ('cancel', 'cancel'))


@tagged('post_install', '-at_install', 'liwan')
class TestInboxDeliveredCancel(OrderCase):

    @classmethod
    def setUpClass(cls):
        if 'liwan_inbox' not in Registry(get_db_name())._init_modules:
            reason = 'liwan_inbox is not installed: there is no cart to cancel'
            raise SkipTest(reason)
        super().setUpClass()
        company = cls.conversation.company_id
        InventorySalesCase.warehouse_of.__func__(cls, company, 'IXW')
        cls.env['liwan.sales.settings']._liwan_current().write({'delivery_mode': 'picking', 'goods_invoice_policy_default': 'ordered'})

    def paid_order(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        self.assertEqual(self.checkout(order).status_code, 200)
        self.pay(order._liwan_sale_orders(), 200.0)
        sale_order = order._liwan_sale_orders().sudo()
        self.assertEqual((sale_order.state, len(sale_order.picking_ids)), ('sale', 1))
        return order, sale_order

    def test_an_agent_cannot_cancel_a_delivered_cart(self):
        order, sale_order = self.paid_order()
        picking = sale_order.picking_ids
        for move in picking.move_ids:
            move.write({'quantity': move.product_uom_qty, 'picked': True})
        validate(picking)
        messages = self.conversation.message_ids
        invoices = sale_order.invoice_ids
        response = self.api('POST', self.order_path(order, '/cancel'))
        self.assertError(response, 403, 'transition_forbidden')
        self.env.invalidate_all()
        self.assertEqual((sale_order.state, picking.state, order.state), ('sale', 'done', 'ordered'))
        self.assertEqual((self.conversation.message_ids, sale_order.invoice_ids), (messages, invoices))

    def test_an_agent_cancels_a_paid_cart_whose_goods_are_still_here(self):
        order, sale_order = self.paid_order()
        response = self.api('POST', self.order_path(order, '/cancel'))
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertEqual((sale_order.state, sale_order.picking_ids.state), ('cancel', 'cancel'))
