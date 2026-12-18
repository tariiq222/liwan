# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stock's sale_stock makes a delivery for every goods sale; Inventory switches that off until a delivery setting turns it on."""
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import put_stock, storable_product, validate
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan')
class TestSaleGuard(LiwanInventoryCase):

    def setUp(self):
        super().setUp()
        self.product = storable_product(self.env, 'Sold bolt', list_price=10.0)
        self.partner = self.env['res.partner'].create({'name': 'Sale guard customer'})

    def order(self, quantity=2):
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id,
            'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': quantity, 'price_unit': 10.0})],
        })
        order.action_confirm()
        return order

    def delivery_enabled(self):
        return patch.object(
            type(self.env['liwan.inventory.settings']), '_liwan_delivery_pickings_enabled', return_value=True,
        )

    def test_confirming_a_sale_of_goods_creates_no_delivery_and_delivers_nothing(self):
        order = self.order()
        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.picking_ids)
        self.assertFalse(order.order_line.move_ids)
        self.assertEqual(order.order_line.qty_delivered, 0)

    def test_raising_the_quantity_of_a_confirmed_line_creates_no_delivery_either(self):
        order = self.order()
        order.order_line.product_uom_qty = 5
        self.assertFalse(order.picking_ids)

    def test_a_line_added_to_a_confirmed_order_creates_no_delivery(self):
        order = self.order()
        order.write({'order_line': [Command.create({'product_id': self.product.id, 'product_uom_qty': 1, 'price_unit': 10.0})]})
        self.assertFalse(order.picking_ids)

    def test_a_service_sale_is_unaffected(self):
        service = self.env['product.product'].create({'name': 'Sold service', 'type': 'service', 'list_price': 10.0})
        order = self.env['sale.order'].create({
            'partner_id': self.partner.id,
            'order_line': [Command.create({'product_id': service.id, 'product_uom_qty': 1, 'price_unit': 10.0})],
        })
        order.action_confirm()
        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.picking_ids)

    def test_with_the_hook_on_confirming_creates_the_delivery(self):
        with self.delivery_enabled():
            order = self.order()
        delivery = order.picking_ids
        self.assertEqual(len(delivery), 1)
        self.assertEqual(delivery.move_ids.product_id, self.product)
        self.assertEqual(delivery.move_ids.product_uom_qty, 2)

    def test_a_delivery_beyond_the_stock_leaves_the_delivered_quantity_untouched(self):
        with self.delivery_enabled():
            order = self.order(quantity=4)
        delivery = order.picking_ids
        put_stock(self.env, self.product, delivery.location_id, 1)
        delivery.action_assign()
        delivery.move_ids.quantity = 4
        delivery.move_ids.picked = True
        with self.assertRaises(LiwanAccessRule) as refusal:
            validate(delivery)
        self.assertEqual(refusal.exception.code, 'negative_stock')
        self.env.invalidate_all()
        self.assertEqual(order.order_line.qty_delivered, 0)

    def test_a_delivery_within_the_stock_counts_as_delivered(self):
        with self.delivery_enabled():
            order = self.order(quantity=2)
        delivery = order.picking_ids
        put_stock(self.env, self.product, delivery.location_id, 2)
        delivery.action_assign()
        delivery.move_ids.picked = True
        validate(delivery)
        self.assertEqual(order.order_line.qty_delivered, 2)
