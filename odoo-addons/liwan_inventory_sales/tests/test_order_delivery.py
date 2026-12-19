# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The delivery action of a confirmed staff order and the delivery block of its shape."""
from unittest.mock import patch

from odoo.exceptions import LockError
from odoo.tests import tagged

from .common import INVENTORY_MANAGER, InventorySalesCase

ORDERS = '/api/v1/sales/orders'
DELIVERY_KEYS = {'status', 'lines', 'pickings', 'can_deliver'}
LINE_KEYS = {'line_id', 'product', 'ordered', 'delivered'}


@tagged('post_install', '-at_install', 'liwan')
class TestOrderDelivery(InventorySalesCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A salesperson who also keeps the stock, one who only sells, and a keeper who sells nothing.
        cls.seller = cls._member('is_seller', cls.company, 'liwan_sales.role_sales_agent')
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.seller.id, 'role_id': cls.env.ref(INVENTORY_MANAGER).id, 'company_id': cls.company.id,
        })
        cls.sales_only = cls._member('is_sales_only', cls.company, 'liwan_sales.role_sales_agent')

    def seller_order(self, user=None, confirm=True, quantity=2.0, **values):
        order = self.make_order(user or self.seller, self.company, lines=[self.goods_line(quantity)], **values)
        if confirm:
            order.action_confirm()
        return order

    def deliver_as(self, user, order, expect=200):
        response = self.api_as(user, 'POST', f'{ORDERS}/{order.id}/deliveries', {})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def order_as(self, user, order):
        response = self.api_as(user, 'GET', f'{ORDERS}/{order.id}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_the_action_creates_the_deliveries_once(self):
        order = self.seller_order()
        self.set_delivery('picking')
        before = self.order_as(self.seller, order)['delivery']
        self.assertEqual((before['status'], before['can_deliver'], before['pickings']), ('to_create', True, []))
        body = self.deliver_as(self.seller, order)
        delivery = body['delivery']
        self.assertEqual(set(delivery), DELIVERY_KEYS)
        self.assertEqual(delivery['status'], 'waiting')
        self.assertFalse(delivery['can_deliver'])
        self.assertEqual(len(order.picking_ids), 1)
        self.assertEqual(delivery['pickings'], [{'id': order.picking_ids.id, 'name': order.picking_ids.name, 'state': order.picking_ids.state}])
        self.assertEqual(set(delivery['lines'][0]), LINE_KEYS)
        self.assertEqual((delivery['lines'][0]['ordered'], delivery['lines'][0]['delivered']), (2.0, 0.0))
        self.assertEqual(order.picking_ids.move_ids.product_uom_qty, 2.0)
        again = self.deliver_as(self.seller, order, expect=422)
        self.assertEqual(again['code'], 'nothing_to_deliver')
        self.assertEqual(len(order.picking_ids), 1)

    def test_a_delivered_order_says_so(self):
        self.set_delivery('picking')
        order = self.seller_order()
        self.deliver(order.picking_ids)
        delivery = self.order_as(self.seller, order)['delivery']
        self.assertEqual((delivery['status'], delivery['can_deliver']), ('delivered', False))
        self.assertEqual(delivery['lines'][0]['delivered'], 2.0)
        self.assertEqual(delivery['pickings'][0]['state'], 'done')

    def test_deliveries_off_refuses_the_action_and_hides_the_block(self):
        order = self.seller_order()
        self.assertIsNone(self.order_as(self.seller, order)['delivery'])
        refused = self.deliver_as(self.seller, order, expect=422)
        self.assertEqual(refused['code'], 'delivery_off')
        self.assertFalse(order.picking_ids)

    def test_an_order_that_is_not_confirmed_is_refused(self):
        self.set_delivery('picking')
        order = self.seller_order(confirm=False)
        self.assertEqual(self.deliver_as(self.seller, order, expect=422)['code'], 'order_not_confirmed')
        self.assertIsNone(self.order_as(self.seller, order)['delivery'])

    def test_the_block_starts_at_the_confirmation_and_outlives_a_cancel_that_had_a_delivery(self):
        self.set_delivery('picking')
        order = self.seller_order(confirm=False)
        order.action_quotation_sent()
        self.assertIsNone(self.order_as(self.seller, order)['delivery'])
        order._action_cancel()
        self.assertIsNone(self.order_as(self.seller, order)['delivery'])
        order.action_draft()
        order.action_confirm()
        self.assertEqual(self.order_as(self.seller, order)['delivery']['status'], 'waiting')
        order._action_cancel()
        block = self.order_as(self.seller, order)['delivery']
        self.assertEqual((block['status'], [picking['state'] for picking in block['pickings']]), ('none', ['cancelled']))

    def test_a_locked_order_is_refused(self):
        order = self.seller_order()
        self.set_delivery('picking')
        order.action_lock()
        self.assertEqual(self.deliver_as(self.seller, order, expect=422)['code'], 'order_locked')
        self.assertFalse(self.order_as(self.seller, order)['delivery']['can_deliver'])

    def test_a_held_order_is_a_conflict(self):
        order = self.seller_order()
        self.set_delivery('picking')
        with patch.object(type(order), 'lock_for_update', side_effect=LockError('held')):
            self.assertEqual(self.deliver_as(self.seller, order, expect=409)['code'], 'conflict')
        self.assertFalse(order.picking_ids)

    def test_the_caller_needs_both_capabilities_and_both_applications(self):
        order = self.seller_order()
        self.set_delivery('picking')
        for user in (self.sales_only, self.stock_manager):
            self.assertEqual(self.deliver_as(user, order, expect=403)['code'], 'forbidden')
        self.feature('inventory.enabled', False)
        self.assertEqual(self.deliver_as(self.seller, order, expect=403)['code'], 'feature_not_included')
        self.assertFalse(order.picking_ids)

    def test_an_online_order_or_an_order_of_another_seller_is_not_delivered(self):
        self.set_delivery('picking')
        online = self.make_order(None, self.company, lines=[self.goods_line()], staff=False)
        self.assertEqual(self.deliver_as(self.seller, online, expect=403)['code'], 'forbidden')
        other = self.seller_order(user=self.sales_only, confirm=False)
        other.action_confirm()
        self.assertEqual(self.deliver_as(self.seller, other, expect=404)['code'], 'not_found')

    def test_the_body_takes_no_field(self):
        order = self.seller_order()
        self.set_delivery('picking')
        response = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/deliveries', {'quantity': 1})
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))

    def test_the_pickings_are_null_for_a_sales_only_reader(self):
        self.set_delivery('picking')
        order = self.seller_order(user=self.sales_only)
        delivery = self.order_as(self.sales_only, order)['delivery']
        self.assertIsNone(delivery['pickings'])
        self.assertEqual(delivery['status'], 'waiting')
        self.assertEqual(delivery['lines'][0]['ordered'], 2.0)
        self.assertFalse(delivery['can_deliver'])
        self.assertNotIn(order.picking_ids.name, str(self.order_as(self.sales_only, order)))

    def test_an_order_with_a_done_delivery_is_not_cancelled(self):
        self.set_delivery('picking')
        order = self.seller_order()
        self.assertTrue(self.order_as(self.seller, order)['actions']['cancel'])
        self.deliver(order.picking_ids)
        self.assertFalse(self.order_as(self.seller, order)['actions']['cancel'])
        response = self.api_as(self.seller, 'POST', f'{ORDERS}/{order.id}/cancel', {})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'transition_forbidden'))
        self.assertEqual(order.state, 'sale')

    def test_the_picking_names_its_sale_order_to_a_keeper_without_sales_read(self):
        self.set_delivery('picking')
        order = self.seller_order()
        response = self.api_as(self.stock_manager, 'GET', f'/api/v1/inventory/pickings/{order.picking_ids.id}')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['source'], {'kind': 'sale_order', 'id': order.id, 'name': order.name})
        self.assertEqual(self.api_as(self.stock_manager, 'GET', f'{ORDERS}/{order.id}').status_code, 403)
